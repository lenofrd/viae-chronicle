"""Seed WorldCover → 植被斑块目录转换器（E3，02 文档 §5.2；数据集成边界）。

装配期一次性运行：``sim_extent_mask`` 内 WorldCover 经类别映射表（配置白名单）
→ 同类连通域聚合 + 最小像元数过滤 → 斑块目录与邻接表冻结 → 逐块写
``vegetation_patch_initialized`` 事件（由 ``domains.environment.vegetation``
首 tick 引导消费）。此后 Environment 独立演化，Seed 不再参与状态（ADR 011 §2.5）。

边界口径：

- Environment 领域不导入本模块——栅格运算留在 world 边界（ADR 011 §2.6），
  领域只接收纯数据目录（``VegetationCatalog``）；
- NoData / Mask 外像元不进斑块（不当零，失败关闭口径延续 P2）；
- mask 内出现映射表与排除表之外的类别即报错（显式声明，不静默丢弃）；
- 斑块身份 ``veg-{初始WorldCover类:03d}-{扫描序:03d}``——初始类即演替
  森林锚（针/阔由初始类型锚定，不随机切换）；
- 面积 = 像元数 × 900 m²（Seed v2 契约冻结 30 m 网格，P0 已核验）。
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from vale.config.schema.natural_params import VegetationParams

# Seed v2 契约：30 m 像元（P0 冻结，Loader 已按 manifest 校验网格）。
_CELL_AREA_M2 = 900.0

_NEIGHBORS_4 = ((-1, 0), (1, 0), (0, -1), (0, 1))
_NEIGHBORS_8 = _NEIGHBORS_4 + ((-1, -1), (-1, 1), (1, -1), (1, 1))


@dataclass(frozen=True)
class VegetationPatchSpec:
    """单个斑块的初始目录条目（纯数据；数值全部来自配置白名单）。"""

    patch_id: str
    community_type: str
    initial_class: int
    biomass: float
    area_px: int
    neighbors: tuple[str, ...]


@dataclass(frozen=True)
class VegetationCatalog:
    """装配期冻结的斑块目录（引导输入；运行期不再读 Seed）。"""

    patches: tuple[VegetationPatchSpec, ...]
    ignored_cell_count: int = 0
    dropped_cell_count: int = 0

    @property
    def patch_ids(self) -> tuple[str, ...]:
        return tuple(p.patch_id for p in self.patches)


def build_vegetation_catalog(view, params: VegetationParams) -> VegetationCatalog:
    """WorldCover → 斑块目录（确定性；同类连通域 + 最小像元过滤 + 数量上限）。

    数量超上限时保留最大者（按面积降序、扫描序锚点并列破序），确定性。
    """
    import numpy as np  # 栅格访问依赖 numpy（留在 world 边界）

    agg = params.aggregation
    rasters = view.rasters
    if "worldcover" not in rasters:
        raise ValueError(
            "Seed 缺少 worldcover 资产：植被初始状态（方案 A：结构来自 Seed）需要 WorldCover 类别"
        )
    if "sim_extent_mask" not in rasters:
        raise ValueError("Seed 缺少 sim_extent_mask 资产：植被聚合范围由 Mask 决定")
    cover_layer = rasters["worldcover"]
    mask_layer = rasters["sim_extent_mask"]
    cover = cover_layer.values
    mask = mask_layer.values
    cover_map = {int(code): str(ctype) for code, ctype in agg.worldcover_map.items()}
    ignored = {int(code) for code in agg.ignored_classes}
    nodata = cover_layer.nodata

    # 1) mask 内逐像元归类：映射 / 显式排除 / 未知（失败关闭）。
    cell_class: dict[tuple[int, int], int] = {}
    unknown: set[int] = set()
    ignored_count = 0
    mask_rows, mask_cols = np.nonzero(mask)
    for row, col in zip(mask_rows.tolist(), mask_cols.tolist()):
        raw = cover[row, col]
        if nodata is not None and float(raw) == float(nodata):
            continue  # NoData 不进斑块，不当零（P2 口径）
        value = int(raw)
        if value in cover_map:
            cell_class[(row, col)] = value
        elif value in ignored:
            ignored_count += 1
        else:
            unknown.add(value)
    if unknown:
        raise ValueError(
            "WorldCover 出现未声明的类别（worldcover_map 与 ignored_classes 均未覆盖，"
            f"失败关闭）：{sorted(unknown)}"
        )

    # 2) 同类连通域聚合（扫描序起点 BFS，确定性）。
    conn = _NEIGHBORS_4 if agg.connectivity == 4 else _NEIGHBORS_8
    seen: set[tuple[int, int]] = set()
    components: list[tuple[int, tuple[int, int], list[tuple[int, int]]]] = []
    for start in sorted(cell_class):
        if start in seen:
            continue
        cls = cell_class[start]
        queue = deque([start])
        seen.add(start)
        cells: list[tuple[int, int]] = []
        while queue:
            row, col = queue.popleft()
            cells.append((row, col))
            for d_row, d_col in conn:
                nxt = (row + d_row, col + d_col)
                if nxt in cell_class and nxt not in seen and cell_class[nxt] == cls:
                    seen.add(nxt)
                    queue.append(nxt)
        components.append((cls, start, cells))

    # 3) 最小像元过滤 + 斑块数上限（保留最大者）。
    kept = [comp for comp in components if len(comp[2]) >= agg.min_pixels]
    dropped = sum(len(comp[2]) for comp in components if len(comp[2]) < agg.min_pixels)
    if len(kept) > agg.max_patches:
        kept.sort(key=lambda comp: (-len(comp[2]), comp[1]))
        kept = kept[: agg.max_patches]
    kept.sort(key=lambda comp: comp[1])  # 恢复扫描序（首像元）

    # 4) 斑块身份（扫描序）与像元归属表。类别随 spec 逐块携带，
    #    不得依赖循环外遗留变量（否则所有斑块会被最后一个类别覆盖）。
    cell_patch: dict[tuple[int, int], str] = {}
    specs: list[tuple[str, int, str, int]] = []
    for seq, (cls, _start, cells) in enumerate(kept):
        patch_id = f"veg-{cls:03d}-{seq:03d}"
        for cell in cells:
            cell_patch[cell] = patch_id
        specs.append((patch_id, cls, cover_map[cls], len(cells)))
    # 邻接表（冻结；patch_id 升序去重）。
    adjacency: dict[str, set[str]] = {spec[0]: set() for spec in specs}
    adj = _NEIGHBORS_4 if agg.adjacency == 4 else _NEIGHBORS_8
    for (row, col), patch_id in cell_patch.items():
        for d_row, d_col in adj:
            other = cell_patch.get((row + d_row, col + d_col))
            if other is not None and other != patch_id:
                adjacency[patch_id].add(other)
                adjacency[other].add(patch_id)

    patches: list[VegetationPatchSpec] = []
    for patch_id, initial_class, community_type, area_px in specs:
        type_params = params.types[community_type]
        biomass = round(type_params.initial_biomass_per_m2 * area_px * _CELL_AREA_M2, 6)
        patches.append(
            VegetationPatchSpec(
                patch_id=patch_id,
                community_type=community_type,
                initial_class=initial_class,
                biomass=biomass,
                area_px=area_px,
                neighbors=tuple(sorted(adjacency[patch_id])),
            )
        )
    return VegetationCatalog(
        patches=tuple(patches),
        ignored_cell_count=ignored_count,
        dropped_cell_count=dropped,
    )
