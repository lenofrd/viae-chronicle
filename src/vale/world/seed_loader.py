"""Environment Seed Loader（ADR 011 · P2；数据集成边界，不进领域内部）。

职责：在 ``world/`` 装配边界把已冻结的 Environment Seed 数据包读成
**只读数据视图**，供后续阶段（P3）由 Environment 解释为自身状态。本模块
不写 ``WorldState``、不导入任何领域、不解释变量的生态语义。

契约来源与校验分工：

- 静态契约校验（manifest 头部、资产条目、SHA-256、网格/范围/流域口径）
  复用 ``world.seed_contract.validate_seed_package``，失败关闭；
- 本模块在读取时再按同一冻结契约复核**实际数据载荷**：driver、波段数、
  dtype、宽高、仿射变换、CRS（语义等值 + WKT 冻结参数片段）、NoData、
  掩膜有效像元数、流域面积、矢量图层/几何类型/要素数/外包范围。

拒绝口径：

- 任一项不符即抛 ``SeedLoadError``（code 稳定，供测试与报告断言），
  不静默跳过资产、不隐式改 CRS/重采样、不把 NoData 当零；
- 圆形模拟范围只由 ``sim_extent_mask`` 决定；watershed 是核心水文单元，
  不当全域 Mask；
- 未冻结/未接入的资产（SoilGrids 250 m、CHELSA 900 m）在视图里显式
  报告，不静默丢弃。

只读：三层记录均冻结（字段不可替换）；栅格内部数组置 ``writeable=False``，
对外 ``values`` 返回只读副本；``rasters`` / ``vectors`` / 矢量 ``attributes``
用 ``MappingProxyType`` 包裹（不可增删）；矢量几何以 WKB 字节元组暴露；
源文件只读打开（不修改、不复制 GIS 管线）。注意：这是防误用契约，不是安全沙箱。
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from vale.config.schema.environment_seed import EnvironmentSeedConfig, SeedAsset
from vale.core.grid_space import GridSpace, GridSpec
from vale.world.seed_contract import (
    SeedValidationReport,
    resolve_cache_root,
    seed_world_binding_errors,
    validate_seed_package,
)

# 说明：numpy / rasterio / pyogrio 在函数内延迟导入——`build_world` 装配
# `LazyEnvironmentSeed` 时不能把 GDAL 载入进程（无 seed 查询的运行入口保持零 GDAL）。

# P2 本轮范围（老板 2026-11-26 裁决②）：只加载已冻结资产，其余显式报告。
UNSUPPORTED_ASSETS: tuple[str, ...] = ("soil", "climate")
UNSUPPORTED_MESSAGE = (
    "SoilGrids 250 m（soil）与 CHELSA 900 m（climate）未在本 Seed 冻结、未接入："
    "本轮只加载冻结清单资产，多分辨率 GridSpec/NoData/Mask 口径待后续阶段显式裁决"
    "（ADR 011 §P2/§4，数据分辨率 ≠ Simulation LOD）"
)


class SeedLoadError(Exception):
    """数据载荷与冻结契约不符（失败关闭）。code 稳定，report 可携带静态校验报告。"""

    def __init__(
        self, code: str, message: str, *, report: SeedValidationReport | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.report = report


@dataclass(frozen=True)
class RasterLayer:
    """单个栅格资产的只读视图（保留源值，不填充、不重解释 NoData）。

    只读口径（2026-11-30 修复）：冻结字段、内部数组构造时即置
    ``writeable=False``；对外 ``values`` 每次返回**只读副本**，
    改写副本不影响视图，视图字段亦不可替换。
    """

    asset_id: str
    dtype: str
    nodata: float | None
    _values: np.ndarray
    nodata_count: int

    @property
    def values(self) -> np.ndarray:
        """只读快照（副本）；修改返回值不会污染视图内数据。"""
        snapshot = self._values.copy()
        snapshot.flags.writeable = False
        return snapshot

    def value(self, row: int, col: int) -> float | int:
        """原始像元值；越界显式报错，NoData 原样返回（是否缺失由调用方按语义判定）。"""
        height, width = self._values.shape
        if not (0 <= row < height and 0 <= col < width):
            raise ValueError(
                f"像元越界：资产 {self.asset_id} 为 {height} 行 × {width} 列，"
                f"请求 (row={row}, col={col})"
            )
        return self._values[row, col]

    def is_nodata(self, row: int, col: int) -> bool:
        """是否等于资产自身声明的 NoData（无声明恒 False；类别资产的 0 不代表缺失）。"""
        if self.nodata is None:
            return False
        return float(self.value(row, col)) == self.nodata


@dataclass(frozen=True)
class VectorLayer:
    """单个矢量资产的只读视图（行序 = 文件要素序，确定性）。"""

    asset_id: str
    layer: str
    geometry_type: str
    feature_count: int
    bounds: tuple[float, float, float, float]
    fields: tuple[str, ...]
    attributes: Mapping[str, tuple]
    geometries: tuple[bytes, ...]


@dataclass(frozen=True)
class EnvironmentSeedView:
    """Loader 输出的只读数据视图（P3 由 Environment 解释为初始状态）。"""

    world_id: str
    seed_id: str
    manifest_path: str
    grid_spec: GridSpec
    grid: GridSpace
    rasters: Mapping[str, RasterLayer]
    vectors: Mapping[str, VectorLayer]
    mask_cell_count: int
    watershed_cell_count: int
    watershed_area_km2: float
    unsupported_assets: tuple[str, ...] = UNSUPPORTED_ASSETS
    report: SeedValidationReport | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def asset_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self.rasters)) + tuple(sorted(self.vectors))


def _close(actual: float, expected: float, *, abs_tol: float = 1e-6) -> bool:
    return math.isclose(float(actual), float(expected), rel_tol=1e-9, abs_tol=abs_tol)


def _fail_if(condition: bool, code: str, message: str) -> None:
    if condition:
        raise SeedLoadError(code, message)


def _expected_crs(seed: EnvironmentSeedConfig) -> "CRS":
    from rasterio.crs import CRS

    try:
        return CRS.from_user_input(seed.grid.crs)
    except Exception as exc:  # noqa: BLE001 - 配置层已校验非空，这里表示 CRS 不可解析
        raise SeedLoadError("raster_crs", f"冻结 CRS 无法解析：{exc}") from exc


def _check_crs(actual, expected: "CRS", label: str, fragments: list[str],
               *, prefix: str) -> None:
    from rasterio.crs import CRS

    if actual is None:
        raise SeedLoadError(f"{prefix}_crs", f"{label}：文件未声明 CRS")
    try:
        actual_crs = CRS.from_user_input(actual)
    except Exception as exc:  # noqa: BLE001
        raise SeedLoadError(f"{prefix}_crs", f"{label}：文件 CRS 无法解析：{exc}") from exc
    if actual_crs != expected:
        raise SeedLoadError(
            f"{prefix}_crs",
            f"{label}：CRS 与冻结契约语义不等价（文件={actual_crs.to_proj4()}，"
            f"契约={expected.to_proj4()}）",
        )
    wkt = actual_crs.to_wkt()
    missing = [fragment for fragment in fragments if fragment not in wkt]
    if missing:
        raise SeedLoadError(f"{prefix}_wkt", f"{label}：CRS 的 WKT 缺少冻结参数片段 {missing}")


def _load_raster(path: Path, frozen: SeedAsset, seed: EnvironmentSeedConfig) -> RasterLayer:
    import numpy as np
    import rasterio

    label = f"资产 {frozen.asset_id}"
    try:
        dataset = rasterio.open(path)
    except Exception as exc:  # noqa: BLE001 - 读取失败即拒绝（不降级）
        raise SeedLoadError("raster_open", f"{label} 无法读取：{path}（{exc}）") from exc
    with dataset:
        _fail_if(dataset.driver != "GTiff", "raster_driver",
                 f"{label} 的 driver={dataset.driver!r}，冻结契约要求 GeoTIFF")
        _fail_if(dataset.count != 1, "raster_band_count",
                 f"{label} 有 {dataset.count} 个波段，冻结契约要求单波段")
        _fail_if(dataset.dtypes[0] != frozen.dtype, "raster_dtype",
                 f"{label} 的 dtype={dataset.dtypes[0]!r}，冻结契约={frozen.dtype!r}")
        _fail_if(
            (dataset.width, dataset.height) != (seed.grid.width, seed.grid.height),
            "raster_size",
            f"{label} 尺寸={dataset.width}×{dataset.height}，"
            f"冻结网格={seed.grid.width}×{seed.grid.height}",
        )
        actual_transform = tuple(dataset.transform)[:6]
        mismatched = [
            i for i, (actual, expected) in enumerate(zip(actual_transform, seed.grid.transform))
            if not _close(actual, expected)
        ]
        _fail_if(bool(mismatched), "raster_transform",
                 f"{label} 仿射变换 {actual_transform} 与冻结契约 {tuple(seed.grid.transform)} 不符"
                 f"（差异系数下标 {mismatched}）")
        if frozen.nodata is None:
            _fail_if(dataset.nodata is not None, "raster_nodata",
                     f"{label} 声明了 NoData={dataset.nodata!r}，冻结契约要求无 NoData 定义")
        else:
            _fail_if(
                dataset.nodata is None or not _close(dataset.nodata, frozen.nodata),
                "raster_nodata",
                f"{label} 的 NoData={dataset.nodata!r}，冻结契约={frozen.nodata!r}",
            )
        _check_crs(dataset.crs, _expected_crs(seed), label, seed.grid.wkt_fragments,
                   prefix="raster")

        values = dataset.read(1)
    nodata_count = 0
    if frozen.nodata is not None:
        nodata_count = int(np.count_nonzero(values == np.asarray(frozen.nodata, dtype=values.dtype)))
    values.flags.writeable = False
    return RasterLayer(
        asset_id=frozen.asset_id,
        dtype=frozen.dtype or str(values.dtype),
        nodata=frozen.nodata,
        _values=values,
        nodata_count=nodata_count,
    )


def _wkb_points(blob: bytes) -> list[tuple[float, float]]:
    """解析 WKB 点序列（Point/LineString/MultiLineString）；其余几何显式拒绝。"""
    data = bytes(blob)
    if len(data) < 9:
        raise SeedLoadError("vector_wkb", f"WKB 长度不足：{len(data)} 字节")
    order = "<" if data[0] == 1 else ">"
    geometry_type = struct.unpack(order + "I", data[1:5])[0]
    base = geometry_type % 1000  # ISO WKB 的 Z/M 标志（1002 等）
    if base == 1:
        return [struct.unpack(order + "dd", data[5:21])]
    if base == 2:
        count = struct.unpack(order + "I", data[5:9])[0]
        return [
            struct.unpack(order + "dd", data[9 + 16 * i: 25 + 16 * i])
            for i in range(count)
        ]
    if base == 5:
        count = struct.unpack(order + "I", data[5:9])[0]
        points: list[tuple[float, float]] = []
        offset = 9
        for _ in range(count):
            sub = data[offset:]
            sub_order = "<" if sub[0] == 1 else ">"
            sub_count = struct.unpack(sub_order + "I", sub[5:9])[0]
            points.extend(
                struct.unpack(sub_order + "dd", sub[9 + 16 * i: 25 + 16 * i])
                for i in range(sub_count)
            )
            offset += 9 + 16 * sub_count
        return points
    raise SeedLoadError(
        "vector_geometry", f"不支持的 WKB 几何类型 {geometry_type}（冻结契约仅 LineString）"
    )


def _load_vector(path: Path, frozen: SeedAsset, seed: EnvironmentSeedConfig) -> VectorLayer:
    import numpy as np
    import pyogrio
    from pyogrio.raw import read as read_vectors

    label = f"资产 {frozen.asset_id}"
    try:
        info = pyogrio.read_info(path, layer=frozen.layer)
        meta, _fids, geometries, field_data = read_vectors(
            path, layer=frozen.layer, return_fids=True
        )
    except Exception as exc:  # noqa: BLE001 - 读取失败即拒绝
        raise SeedLoadError("vector_open", f"{label} 无法读取：{path}（{exc}）") from exc

    _fail_if(info["features"] != frozen.feature_count, "vector_feature_count",
             f"{label} 要素数={info['features']}，冻结契约={frozen.feature_count}")
    _fail_if(info["geometry_type"] not in (frozen.geometry_types or []), "vector_geometry_type",
             f"{label} 几何类型={info['geometry_type']!r}，冻结契约={frozen.geometry_types}")
    _check_crs(info["crs"], _expected_crs(seed), label, seed.grid.wkt_fragments,
               prefix="vector")

    points: list[tuple[float, float]] = []
    for blob in geometries:
        points.extend(_wkb_points(blob))
    if not points:
        raise SeedLoadError("vector_bounds", f"{label} 无可用几何点，无法核对外包范围")
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    bounds = (min(xs), min(ys), max(xs), max(ys))
    expected = frozen.bounds_albers_m or []
    if len(expected) != 4 or any(
        not _close(actual, target, abs_tol=0.05) for actual, target in zip(bounds, expected)
    ):
        raise SeedLoadError(
            "vector_bounds",
            f"{label} 外包范围={tuple(round(v, 2) for v in bounds)}，冻结契约={tuple(expected)}",
        )

    fields = tuple(str(name) for name in meta["fields"])
    attributes = {
        name: tuple(np.asarray(column).tolist())
        for name, column in zip(fields, field_data)
    }
    return VectorLayer(
        asset_id=frozen.asset_id,
        layer=frozen.layer or "",
        geometry_type=str(info["geometry_type"]),
        feature_count=int(info["features"]),
        bounds=tuple(round(v, 2) for v in bounds),
        fields=fields,
        attributes=MappingProxyType(attributes),
        geometries=tuple(bytes(blob) for blob in geometries),
    )


class LazyEnvironmentSeed:
    """延迟加载壳（P3 装配接线）：首次查询时读取，避免启动即依赖外部数据。

    由 ``world.assembly.build_world`` 在世界配置含 ``environment_seed`` 时创建，
    挂到 ``world.environment_seed_source``；`EnvironmentQuery` 首次读取时调用
    ``get()``。加载失败抛 ``SeedLoadError``（失败关闭），成功结果在 world 生命周期内复用。
    """

    def __init__(
        self,
        world_id: str,
        seed: EnvironmentSeedConfig,
        cache_root: Path | None = None,
    ) -> None:
        self._world_id = world_id
        self._seed = seed
        self._cache_root = cache_root
        self._view: EnvironmentSeedView | None = None
        self._loaded = False

    @property
    def loaded(self) -> bool:
        return self._loaded

    def get(self) -> EnvironmentSeedView:
        if not self._loaded:
            self._view = load_environment_seed(self._world_id, self._seed, self._cache_root)
            self._loaded = True
        assert self._view is not None
        return self._view


def grid_spec_from_seed(seed: EnvironmentSeedConfig) -> GridSpec:
    """从冻结契约生成网格规格（读数据前即可用；Loader 与节点映射共用）。"""
    return GridSpec(
        grid_id=f"{seed.seed_id}:{seed.grid.resolution_m:g}m",
        crs=seed.grid.crs,
        transform=tuple(seed.grid.transform),
        width=seed.grid.width,
        height=seed.grid.height,
        pixel_size=seed.grid.resolution_m,
        nodata=seed.grid.nodata,
        version=seed.seed_id,
    )


def load_environment_seed(
    world_id: str,
    seed: EnvironmentSeedConfig,
    cache_root: Path | None = None,
) -> EnvironmentSeedView:
    """按冻结契约加载数据包，返回只读视图；任一不符抛 ``SeedLoadError``。"""
    import numpy as np

    binding_errors = seed_world_binding_errors(world_id, seed)
    if binding_errors:
        raise SeedLoadError("world_binding", "；".join(binding_errors))

    root = Path(cache_root) if cache_root is not None else resolve_cache_root()
    report = validate_seed_package(seed, root)
    if not report.ok:
        raise SeedLoadError(
            "seed_contract",
            "Seed 静态契约校验失败：" + "；".join(f"[{i.code}] {i.message}" for i in report.issues),
            report=report,
        )

    package_dir = root / seed.location.package_dir
    manifest_dir = (package_dir / seed.manifest_file).parent
    grid_spec = grid_spec_from_seed(seed)

    rasters: dict[str, RasterLayer] = {}
    vectors: dict[str, VectorLayer] = {}
    for frozen in seed.required_assets:
        path = manifest_dir / Path(frozen.file).name
        if not path.is_file():
            raise SeedLoadError("asset_file_missing", f"资产 {frozen.asset_id} 的本地文件不存在：{path}")
        if frozen.format == "GeoTIFF":
            rasters[frozen.asset_id] = _load_raster(path, frozen, seed)
        else:
            vectors[frozen.asset_id] = _load_vector(path, frozen, seed)

    mask_asset = seed.scope.mask_asset
    mask = rasters.get(mask_asset)
    if mask is None:
        raise SeedLoadError("mask_asset", f"模拟范围掩膜资产 {mask_asset!r} 未按 GeoTIFF 加载")
    unexpected = np.unique(mask.values[(mask.values != 0) & (mask.values != 1)])
    _fail_if(unexpected.size > 0, "mask_values",
             f"模拟范围掩膜 {mask_asset} 含 0/1 之外的值 {unexpected[:5].tolist()}")
    rows, cols = np.nonzero(mask.values == 1)
    mask_cell_count = int(rows.size)
    _fail_if(mask_cell_count != seed.scope.pixel_count, "mask_pixel_count",
             f"模拟范围有效像元数={mask_cell_count}，冻结契约 scope.pixel_count="
             f"{seed.scope.pixel_count}")
    grid = GridSpace(grid_spec, valid_cells=zip(rows.tolist(), cols.tolist()))

    watershed_asset = seed.core_watershed.asset
    watershed = rasters.get(watershed_asset)
    if watershed is None:
        raise SeedLoadError("watershed_asset",
                            f"核心流域资产 {watershed_asset!r} 未按 GeoTIFF 加载")
    watershed_cell_count = int(np.count_nonzero(watershed.values == 1))
    pixel_area_km2 = (seed.grid.resolution_m ** 2) / 1e6
    watershed_area = watershed_cell_count * pixel_area_km2
    _fail_if(
        abs(watershed_area - seed.core_watershed.area_km2) > 0.01,
        "watershed_area",
        f"核心流域面积={watershed_area:.4f} km²（{watershed_cell_count} 像元），"
        f"冻结契约={seed.core_watershed.area_km2} km²",
    )
    share = watershed_cell_count / mask_cell_count * 100
    _fail_if(
        abs(share - seed.core_watershed.share_of_scope_pct) > 0.01,
        "watershed_share",
        f"核心流域占模拟范围={share:.4f}%，冻结契约={seed.core_watershed.share_of_scope_pct}%",
    )

    notes = list(report.notes)
    notes.append(UNSUPPORTED_MESSAGE)
    return EnvironmentSeedView(
        world_id=world_id,
        seed_id=seed.seed_id,
        manifest_path=report.manifest_path,
        grid_spec=grid_spec,
        grid=grid,
        rasters=MappingProxyType(rasters),
        vectors=MappingProxyType(vectors),
        mask_cell_count=mask_cell_count,
        watershed_cell_count=watershed_cell_count,
        watershed_area_km2=watershed_area,
        unsupported_assets=UNSUPPORTED_ASSETS,
        report=report,
        notes=tuple(notes),
    )
