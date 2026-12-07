"""节点地理坐标生成器（P3 第三轮；老板 2026-11-30 裁决）。

口径（老板拍板）：

- **世界生成仍由我们自己的生成器决定**（节点、地形、聚落、路网不变）；
  Seed 数据是**参考数据库**，只在登记坐标时做软加权（低坡度、覆盖相近
  优先），**不否决、不导致生成失败**。
- **类型分区 + 顺序栅格**：以冻结锚点为原点，按切比雪夫半径分圈、按方位
  分扇区——核心圈放聚落（social/residential），东扇区放田块，北扇区放
  资源点，西扇区放水域，外环放山地点；扇区内按（半径、软参考得分、
  行、列）全序取格，同扇区节点依次占位。
- 唯一硬约束：坐标必须在 ``sim_extent_mask`` 有效像元内、节点之间保持
  最小间距（默认 2 格）。节点数远小于有效像元数（约 35 万），因此软参考
  不会让生成失败；极端情况（扇区耗尽）回退到全网格最近候选，仍不失败。
- 产物：``EnvironmentMappingConfig``（节点 → Albers 米坐标），随
  ``XiguGenerationResult`` 返回；验收快照由 ``.check/`` 脚本导出，不入库。

参数为临时值，待长期方案复核（[调参]）。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from vale.config.schema.environment_mapping import EnvironmentMappingConfig, NodeCellBinding
from vale.config.schema.spatial_units import NodeType, SpatialNode

# ESA WorldCover 类别码 -> 与节点类型的贴合度（0..1，临时值）。
_PREFERRED_COVER: dict[str, dict[int, float]] = {
    "social": {50: 1.0, 30: 0.4},
    "residential": {50: 1.0, 30: 0.4},
    "field": {40: 1.0, 30: 0.6},
    "resource": {10: 1.0, 20: 0.5},
    "water": {80: 1.0, 90: 0.5},
    "mountain": {60: 1.0, 10: 0.5},
}
_SECTOR_BY_TYPE: dict[str, str] = {
    "social": "CORE",
    "residential": "CORE",
    "field": "FIELD",
    "resource": "RESOURCE",
    "water": "WATER",
    "mountain": "MOUNTAIN",
}

_FALLBACK_ORDER = ("OVERFLOW", "CORE", "FIELD", "RESOURCE", "WATER")
_ALLOWED_SECTORS = {"CORE", "FIELD", "RESOURCE", "WATER", "MOUNTAIN", "OVERFLOW"}
# 分区覆盖时软参考所用的贴合度档（山神庙按山地偏好，而不是 social 的聚落偏好）。
_SECTOR_PREFERENCE = {
    "CORE": "residential",
    "FIELD": "field",
    "RESOURCE": "resource",
    "WATER": "water",
    "MOUNTAIN": "mountain",
}


def _cursor_key(preference: str, sequence: str) -> tuple[str, str]:
    """游标身份 = 候选列表身份（偏好键 + 扇区名），不用节点类型。

    ``geo_sector`` 覆盖时偏好键 ≠ 类型名；若用类型作游标键，同偏好但不同
    类型的节点会各自从 0 重扫同一数组（2026-11-30 修复）。
    """
    return (preference, sequence)


def _fallback_chain(primary: str) -> tuple[str, ...]:
    """主选在前、回退按固定顺序且**不重复**（primary 可能本就在回退表内）。"""
    chain = [primary]
    for name in _FALLBACK_ORDER:
        if name not in chain:
            chain.append(name)
    return tuple(chain)


@dataclass(frozen=True)
class GeorefParams:
    """临时值，待长期方案复核（[调参]）：核心圈半径、外环、最小间距与软参考权重。"""

    core_radius_cells: int = 8
    outer_ring_cells: int = 24
    min_spacing_cells: int = 2
    slope_penalty: float = 0.5
    cover_bonus: float = 0.5


@dataclass(frozen=True)
class GeorefResult:
    mapping: EnvironmentMappingConfig
    summary: dict


def _sector_masks(dr: np.ndarray, dc: np.ndarray, params: GeorefParams) -> dict[str, np.ndarray]:
    radius = np.maximum(np.abs(dr), np.abs(dc))
    angle = np.degrees(np.arctan2(dr, dc))  # 北为正 y，东为正 x
    core = radius <= params.core_radius_cells
    outer = radius > params.outer_ring_cells
    east = (angle > -45) & (angle <= 45)
    north = (angle > 45) & (angle <= 135)
    west = (angle > 135) | (angle <= -135)
    return {
        "CORE": core & ~outer,
        "FIELD": east & ~core & ~outer,
        "RESOURCE": north & ~core & ~outer,
        "WATER": west & ~core & ~outer,
        "MOUNTAIN": outer,
        "OVERFLOW": ~core & ~outer & ~east & ~north & ~west,
    }


def _score(
    node_type: str,
    cover: np.ndarray | None,
    slope_norm: np.ndarray | None,
    params: GeorefParams,
    size: int,
) -> np.ndarray:
    score = np.zeros(size, dtype="float64")
    if cover is not None:
        preference = _PREFERRED_COVER.get(node_type, {})
        for code, weight in preference.items():
            score += params.cover_bonus * weight * (cover == code)
    if slope_norm is not None:
        score -= params.slope_penalty * np.nan_to_num(slope_norm, nan=0.0)
    return score


def _ordered(candidates: np.ndarray, radius: np.ndarray, score: np.ndarray,
             rows: np.ndarray, cols: np.ndarray) -> np.ndarray:
    """扇区内全序：软参考得分优先，同分按半径、行、列（确定性）。"""
    order = np.lexsort((cols[candidates], rows[candidates], radius[candidates],
                        -score[candidates]))
    return candidates[order]


def georeference_nodes(
    view,
    anchor_xy: tuple[float, float],
    nodes: list[SpatialNode],
    params: GeorefParams | None = None,
) -> GeorefResult:
    """为每个节点登记唯一有效像元，返回映射与汇总（确定性、软参考、不失败）。"""
    cfg = params or GeorefParams()
    grid = view.grid
    anchor = grid.locate(*anchor_xy)
    if anchor is None:
        raise ValueError(f"锚点 {anchor_xy} 不在冻结网格内，无法建立节点坐标")

    mask_layer = view.rasters.get("sim_extent_mask")
    if mask_layer is None:
        raise ValueError("缺少 sim_extent_mask：节点坐标必须落在模拟范围内")
    rows_all, cols_all = np.nonzero(mask_layer.values == 1)
    if rows_all.size == 0:
        raise ValueError("sim_extent_mask 无有效像元，无法登记节点坐标")

    dr = anchor.row - rows_all  # 北为正
    dc = cols_all - anchor.col
    radius = np.maximum(np.abs(dr), np.abs(dc))
    sectors = _sector_masks(dr, dc, cfg)

    cover_layer = view.rasters.get("worldcover")
    cover = cover_layer.values[rows_all, cols_all] if cover_layer is not None else None
    slope_layer = view.rasters.get("slope")
    slope_norm = None
    if slope_layer is not None:
        raw = slope_layer.values[rows_all, cols_all].astype("float64")
        if slope_layer.nodata is not None:
            raw = np.where(raw == slope_layer.nodata, np.nan, raw)
        peak = np.nanmax(raw) if np.isfinite(raw).any() else 0.0
        slope_norm = raw / peak if peak > 0 else np.zeros_like(raw)

    def _primary(node: SpatialNode) -> str:
        override = (node.attributes or {}).get("geo_sector")
        primary = override or _SECTOR_BY_TYPE.get(node.type.value, "OVERFLOW")
        if primary not in _ALLOWED_SECTORS:
            raise ValueError(
                f"节点 {node.id!r} 的 geo_sector={primary!r} 非法，"
                f"允许值：{sorted(_ALLOWED_SECTORS)}"
            )
        return primary

    def _preference_key(node: SpatialNode, primary: str) -> str:
        if (node.attributes or {}).get("geo_sector"):
            return _SECTOR_PREFERENCE.get(primary, node.type.value)
        return node.type.value

    by_pref: dict[str, tuple[np.ndarray, dict[str, np.ndarray]]] = {}
    for key in {_preference_key(node, _primary(node)) for node in nodes}:
        score = _score(key, cover, slope_norm, cfg, rows_all.size)
        all_idx = np.arange(rows_all.size)
        by_pref[key] = (
            _ordered(all_idx, radius, score, rows_all, cols_all),
            {name: _ordered(np.nonzero(mask_)[0], radius, score, rows_all, cols_all)
             for name, mask_ in sectors.items()},
        )

    spacing = max(1, cfg.min_spacing_cells)
    taken: dict[tuple[int, int], list[tuple[int, int]]] = {}

    def _fits(row: int, col: int) -> bool:
        bucket = (row // spacing, col // spacing)
        for br in (bucket[0] - 1, bucket[0], bucket[0] + 1):
            for bc in (bucket[1] - 1, bucket[1], bucket[1] + 1):
                for prow, pcol in taken.get((br, bc), ()):
                    if max(abs(prow - row), abs(pcol - col)) < spacing:
                        return False
        return True

    def _assign(candidates: np.ndarray, cursors: dict[str, int]) -> tuple[int, int] | None:
        while cursors["i"] < candidates.size:
            index = int(candidates[cursors["i"]])
            cursors["i"] += 1
            row, col = int(rows_all[index]), int(cols_all[index])
            if _fits(row, col):
                taken.setdefault((row // spacing, col // spacing), []).append((row, col))
                return row, col
        return None

    bindings: list[NodeCellBinding] = []
    sector_counts: dict[str, int] = {}
    fallback_count = 0
    cursors: dict[tuple[str, str], dict[str, int]] = {}
    for node in sorted(nodes, key=lambda item: (item.type.value, item.id)):
        primary = _primary(node)
        preference = _preference_key(node, primary)
        global_list, sector_lists = by_pref[preference]
        picked = None
        for sequence in _fallback_chain(primary):
            cursor = cursors.setdefault(_cursor_key(preference, sequence), {"i": 0})
            candidates = sector_lists[sequence]
            picked = _assign(candidates, cursor)
            if picked is not None:
                if sequence != primary:
                    fallback_count += 1
                sector_counts[sequence] = sector_counts.get(sequence, 0) + 1
                break
        if picked is None:
            cursor = cursors.setdefault(_cursor_key(preference, "GLOBAL"), {"i": 0})
            picked = _assign(global_list, cursor)
            if picked is None:
                raise ValueError(
                    f"有效像元不足以登记节点坐标（节点 {node.id}）："
                    f"有效像元 {rows_all.size} 个，间距 {spacing} 格"
                )
            fallback_count += 1
            sector_counts["GLOBAL"] = sector_counts.get("GLOBAL", 0) + 1
        x, y = grid.cell_center(*picked)
        bindings.append(NodeCellBinding(node=node.id, x=round(x, 3), y=round(y, 3)))

    summary = {
        "nodes": len(bindings),
        "anchor_cell": [anchor.row, anchor.col],
        "valid_cells": int(rows_all.size),
        "by_sector": dict(sorted(sector_counts.items())),
        "fallback_nodes": fallback_count,
        "params": {
            "core_radius_cells": cfg.core_radius_cells,
            "outer_ring_cells": cfg.outer_ring_cells,
            "min_spacing_cells": cfg.min_spacing_cells,
            "slope_penalty": cfg.slope_penalty,
            "cover_bonus": cfg.cover_bonus,
        },
    }
    return GeorefResult(
        mapping=EnvironmentMappingConfig(nodes=sorted(bindings, key=lambda item: item.node)),
        summary=summary,
    )
