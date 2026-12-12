"""跨领域只读查询契约（ADR 009 §2.5 / 迁移计划 P2）。

查询只读，不改变状态，也不暴露对方内部结构：调用方拿到的是值或只读视图。
写入经写入契约（ResourceService / EcologicalImpact）路由到状态所有者结算，
契约本身不写状态（P3c 起由架构测试红线强制）。
"""
from __future__ import annotations

from types import MappingProxyType
from typing import Any, Mapping, Optional

from vale.config.schema.natural_params import Season, WeatherType
from vale.config.schema.spatial_units import SpatialNode
from vale.core.grid_space import CellRef, CellValidity
from vale.core.snapshots import ClimateSnapshot
from vale.core.world import World

_DEFAULT_SEASON = Season.SPRING
_DEFAULT_WEATHER = WeatherType.SUNNY
# 田块动态地力中性值（crops.md §4.5）；田块生态状态所有权归环境域（2026-11-21 裁决）。
DEFAULT_FIELD_FERTILITY = 1.0


def _is_field_node(node: SpatialNode) -> bool:
    """田地判定：类型为 field 且不是抽象区域（与既有口径一致）。"""
    return (
        getattr(node.type, "value", node.type) == "field"
        and not node.attributes.get("abstract_zone")
    )


class EnvironmentQuery:
    """自然环境只读快照：气候、水文与由此派生的农事系数。"""

    @staticmethod
    def _climate(world: World) -> Optional[ClimateSnapshot]:
        """域内派生读取（不复制，仅供本类只读派生用）。"""
        return world.state.environment.climate

    @staticmethod
    def climate(world: World) -> Optional[ClimateSnapshot]:
        """气候快照的独立副本：调用方改副本不会影响环境域状态（P6 只读契约）。"""
        climate = EnvironmentQuery._climate(world)
        return climate.model_copy() if climate is not None else None

    @staticmethod
    def season(world: World) -> Season:
        climate = EnvironmentQuery._climate(world)
        return climate.season if climate is not None else _DEFAULT_SEASON

    @staticmethod
    def weather(world: World) -> WeatherType:
        climate = EnvironmentQuery._climate(world)
        return climate.current_weather if climate is not None else _DEFAULT_WEATHER

    @staticmethod
    def temperature_c(world: World) -> float:
        climate = EnvironmentQuery._climate(world)
        return climate.temperature_c if climate is not None else 0.0

    @staticmethod
    def year(world: World) -> int:
        climate = EnvironmentQuery._climate(world)
        return climate.year if climate is not None else 1

    @staticmethod
    def season_name(world: World) -> str:
        """季节名；气候尚未初始化时返回空串（保持旧读取口径）。"""
        climate = EnvironmentQuery._climate(world)
        return climate.season.value if climate is not None else ""

    @staticmethod
    def weather_name(world: World) -> str:
        """天气名；气候尚未初始化时返回空串（保持旧读取口径）。"""
        climate = EnvironmentQuery._climate(world)
        return climate.current_weather.value if climate is not None else ""

    @staticmethod
    def irrigation_gear(world: World) -> str:
        return world.state.environment.irrigation_gear

    @staticmethod
    def moisture_factor(world: World) -> float:
        """灌溉档 → moisture 系数（任务30；004 §2.7）；未知档位按 1.0 降级。"""
        gear = EnvironmentQuery.irrigation_gear(world)
        if not gear:
            return 1.0
        table = world.config.natural_params.hydrology_evolution.moisture_by_gear
        return float(table.get(gear, 1.0))

    @staticmethod
    def field_growth(world: World, node_id: str) -> float:
        """田块长势只读快照（0–100；未引导的田块按 0.0）。"""
        return float(world.state.environment.field_growth.get(node_id, 0.0))

    @staticmethod
    def fertility_factor(world: World, node_id: str) -> float:
        """田块动态地力只读快照（动态乘数；未引导按中性值 1.0）。"""
        return float(world.state.environment.fertility_factor.get(
            node_id, DEFAULT_FIELD_FERTILITY
        ))

    # --- P3：Environment Seed 静态场（只读；world 旁挂视图，不进 WorldState） ---
    # 坐标口径：Albers 等积投影地图坐标（米）。本地过程网格（64×40 合成拓扑）
    # 与 Albers 网格的映射按老板 2026-11-27 裁决本轮不做，勿把本地 x/y 直接传入。
    # 缺资产、Mask 外、无值（NoData）一律返回 None，不退回 0（NoData ≠ 0）。

    _SEED_LAYERS = {
        "elevation": "dem",
        "slope": "slope",
        "aspect": "aspect",
        "land_cover": "worldcover",
    }
    _TPI_ASSETS = {300: "tpi_300m", 1000: "tpi_1000m", 3000: "tpi_3000m"}

    @staticmethod
    def environment_seed(world: World):
        """旁挂的只读 Seed 视图；无 ``environment_seed`` 配置时返回 None。

        首次调用触发延迟加载（失败关闭，抛 ``SeedLoadError``）；同一 world 内复用。
        """
        source = getattr(world, "environment_seed_source", None)
        if source is not None:
            return source.get()
        return getattr(world, "environment_seed", None)

    @staticmethod
    def _seed_value_at_cell(world: World, cell: CellRef, asset_id: str) -> Optional[float]:
        view = EnvironmentQuery.environment_seed(world)
        if view is None:
            return None
        if view.grid.validity(cell.row, cell.col) is not CellValidity.VALID:
            return None
        layer = view.rasters.get(asset_id)
        if layer is None or layer.is_nodata(cell.row, cell.col):
            return None
        return float(layer.value(cell.row, cell.col))

    @staticmethod
    def _seed_value(world: World, x: float, y: float, asset_id: str) -> Optional[float]:
        view = EnvironmentQuery.environment_seed(world)
        if view is None:
            return None
        cell = view.grid.locate(x, y)
        if cell is None:
            return None
        return EnvironmentQuery._seed_value_at_cell(world, cell, asset_id)

    @staticmethod
    def in_sim_extent(world: World, x: float, y: float) -> bool:
        """坐标是否落在 ``sim_extent_mask`` 的模拟范围内（网格外/Mask 外均 False）。"""
        view = EnvironmentQuery.environment_seed(world)
        if view is None:
            return False
        cell = view.grid.locate(x, y)
        return cell is not None and view.grid.validity(cell.row, cell.col) is CellValidity.VALID

    @staticmethod
    def elevation_at(world: World, x: float, y: float) -> Optional[float]:
        return EnvironmentQuery._seed_value(world, x, y, "dem")

    @staticmethod
    def slope_at(world: World, x: float, y: float) -> Optional[float]:
        return EnvironmentQuery._seed_value(world, x, y, "slope")

    @staticmethod
    def aspect_at(world: World, x: float, y: float) -> Optional[float]:
        return EnvironmentQuery._seed_value(world, x, y, "aspect")

    @staticmethod
    def land_cover_at(world: World, x: float, y: float) -> Optional[float]:
        """ESA WorldCover 类别码（不解释为生物量/年龄结构；ADR 011 §2.4）。"""
        return EnvironmentQuery._seed_value(world, x, y, "worldcover")

    @staticmethod
    def tpi_at(world: World, x: float, y: float, scale_m: int = 300) -> Optional[float]:
        asset = EnvironmentQuery._TPI_ASSETS.get(scale_m)
        if asset is None:
            raise ValueError(
                f"tpi_at 只支持 300/1000/3000 m 三种尺度，实际为 {scale_m!r}"
            )
        return EnvironmentQuery._seed_value(world, x, y, asset)

    # --- E3/E4：植被斑块只读（供 Wildlife 经查询契约读；返回标量/元组，不暴露可变对象） ---

    @staticmethod
    def vegetation_patch_ids(world: World) -> tuple[str, ...]:
        """全部斑块 id；未引导/无植被模块返回空元组。"""
        return tuple(world.state.environment.vegetation_patches)

    @staticmethod
    def patch_biomass(world: World, patch_id: str) -> float:
        patch = world.state.environment.vegetation_patches.get(patch_id)
        return float(patch.biomass) if patch is not None else 0.0

    @staticmethod
    def patch_community_type(world: World, patch_id: str) -> str:
        patch = world.state.environment.vegetation_patches.get(patch_id)
        return patch.community_type if patch is not None else ""

    @staticmethod
    def patch_area_ha(world: World, patch_id: str) -> float:
        """斑块面积（公顷）：30 m 像元 × area_px / 10000。"""
        patch = world.state.environment.vegetation_patches.get(patch_id)
        if patch is None:
            return 0.0
        return round(patch.area_px * 900.0 / 10000.0, 6)

    @staticmethod
    def patch_neighbors(world: World, patch_id: str) -> tuple[str, ...]:
        patch = world.state.environment.vegetation_patches.get(patch_id)
        return tuple(patch.neighbors) if patch is not None else ()

    @staticmethod
    def water_level_ratio(world: World) -> float:
        """当前水位库存占容量比 [0,1]（E4 饮水胁迫只读；不写水源库存）。"""
        return float(world.state.environment.water_level_ratio)

    # --- P3 第二轮：节点 ↔ Cell 显式登记（world.grid_binding，不进 WorldState） ---

    @staticmethod
    def cell_of(world: World, node_id: str) -> Optional[CellRef]:
        """节点登记的像元；未登记映射/未登记节点返回 None（映射必须显式）。"""
        binding = getattr(world, "grid_binding", None)
        if binding is None:
            return None
        cells = binding.cells_of(node_id)
        if not cells:
            return None
        return min(cells, key=lambda cell: (cell.row, cell.col))

    @staticmethod
    def in_sim_extent_node(world: World, node_id: str) -> bool:
        """节点所在像元是否落在模拟范围内（未映射/Mask 外均 False）。"""
        cell = EnvironmentQuery.cell_of(world, node_id)
        if cell is None:
            return False
        view = EnvironmentQuery.environment_seed(world)
        if view is None:
            return False
        return view.grid.validity(cell.row, cell.col) is CellValidity.VALID

    @staticmethod
    def elevation_at_node(world: World, node_id: str) -> Optional[float]:
        """节点所在像元的高程；未映射/Mask 外/NoData 返回 None。"""
        cell = EnvironmentQuery.cell_of(world, node_id)
        if cell is None:
            return None
        return EnvironmentQuery._seed_value_at_cell(world, cell, "dem")


class SpatialQuery:
    """空间单元只读查询：节点、田块与面积。通行成本仍由 SpatialIndex 提供。"""

    @staticmethod
    def node(world: World, node_id: str) -> Optional[SpatialNode]:
        for node in world.config.spatial.nodes:
            if node.id == node_id:
                return node
        return None

    @staticmethod
    def field_nodes(world: World) -> tuple[SpatialNode, ...]:
        return tuple(n for n in world.config.spatial.nodes if _is_field_node(n))

    @staticmethod
    def field_ids(world: World) -> tuple[str, ...]:
        return tuple(n.id for n in world.config.spatial.nodes if _is_field_node(n))

    @staticmethod
    def is_field(world: World, node_id: str) -> bool:
        node = SpatialQuery.node(world, node_id)
        return node is not None and _is_field_node(node)

    @staticmethod
    def area(world: World, node_id: str) -> float:
        """田块面积乘数（spatial 节点 ``area``；非田/未知节点按 1.0）。"""
        node = SpatialQuery.node(world, node_id)
        return float(getattr(node, "area", 1.0)) if node is not None else 1.0


class WildlifeQuery:
    """动物只读查询（ADR 009 §2.5）。

    P4 起 ``WildlifeState.pools`` 承载鱼/猎物存量池（``domains.wildlife.wildlife``
    所有者）；P5 填入个体与种群后在此扩展。本类只提供读入口，不得被
    调用方用来修改动物状态。
    """

    @staticmethod
    def populations(world: World) -> Mapping[str, Any]:
        """动物域状态只读视图（当前为池目录快照；P5 扩种群）。"""
        return MappingProxyType(world.state.wildlife.model_dump())

    @staticmethod
    def population_units(world: World) -> Mapping[str, Any]:
        """E4 鸟类聚合种群单元只读快照（键 = unit_id ``{patch_id}:{species_id}``）。

        返回值快照（model_dump），调用方改不到所有者状态；供 viz / 回放 / 报告用。
        """
        return MappingProxyType({
            uid: pop.model_dump(mode="json")
            for uid, pop in world.state.wildlife.populations.items()
        })
