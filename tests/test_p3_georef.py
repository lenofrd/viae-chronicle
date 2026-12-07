"""P3 第三轮验收：生成器输出节点↔像元登记（类型分区 + 顺序栅格 + 软参考）。

裁决（2026-11-30）：世界生成自主；Seed 只作参考数据库（软加权、不否决）；
产物 = 生成结果携带 + `.check/` 验收快照；报告仅汇总。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pytest

from tests.test_p2_seed_loader import PROJ
from vale.config.schema.spatial_units import NodeType, SpatialNode
from vale.core.grid_space import CellValidity, GridSpace, GridSpec
from vale.world.georef import (
    GeorefParams,
    _cursor_key,
    _fallback_chain,
    _score,
    georeference_nodes,
)
from vale.world.xigu import XiguGenerationConfig, generate_xigu_town

WIDTH, HEIGHT = 40, 30
TRANSFORM = (30.0, 0.0, 0.0, 0.0, -30.0, 3000.0)
ANCHOR = (600.0, 2550.0)  # row=15, col=20（网格中心）


@dataclass
class _Layer:
    values: np.ndarray
    nodata: float | None = None


@dataclass
class _View:
    grid: GridSpace
    rasters: dict


def _view(*, cover: np.ndarray | None = None, slope: np.ndarray | None = None) -> _View:
    spec = GridSpec(
        grid_id="georef-fixture", crs=PROJ, transform=TRANSFORM,
        width=WIDTH, height=HEIGHT, pixel_size=30.0, nodata=-9999.0, version="t",
    )
    rasters = {"sim_extent_mask": _Layer(np.ones((HEIGHT, WIDTH), dtype="uint8"))}
    if cover is not None:
        rasters["worldcover"] = _Layer(cover)
    if slope is not None:
        rasters["slope"] = _Layer(slope, nodata=-9999)
    return _View(GridSpace(spec), rasters)


def _nodes(count_residential: int = 6) -> list[SpatialNode]:
    nodes = [
        SpatialNode(id=f"home_{index:02d}", name=f"住宅{index}", type=NodeType.RESIDENTIAL)
        for index in range(count_residential)
    ]
    nodes += [
        SpatialNode(id="well", name="井", type=NodeType.RESOURCE),
        SpatialNode(id="field_01", name="田一", type=NodeType.FIELD),
        SpatialNode(id="field_02", name="田二", type=NodeType.FIELD),
        SpatialNode(id="river", name="河", type=NodeType.WATER),
        SpatialNode(id="deep_mountain", name="深山", type=NodeType.MOUNTAIN),
        SpatialNode(id="shrine", name="祠堂", type=NodeType.SOCIAL),
    ]
    return nodes


def test_georef_is_deterministic() -> None:
    first = georeference_nodes(_view(), ANCHOR, _nodes())
    second = georeference_nodes(_view(), ANCHOR, _nodes())
    assert first.mapping.model_dump() == second.mapping.model_dump()
    assert first.summary == second.summary


def test_all_nodes_get_unique_valid_cells_with_spacing() -> None:
    view = _view()
    result = georeference_nodes(view, ANCHOR, _nodes())
    assert len(result.mapping.nodes) == len(_nodes())

    cells = [view.grid.locate(item.x, item.y) for item in result.mapping.nodes]
    assert all(cell is not None for cell in cells)
    coords = [(cell.row, cell.col) for cell in cells if cell is not None]
    assert len(coords) == len(set(coords))
    assert all(view.grid.validity(row, col) is CellValidity.VALID for row, col in coords)
    spacing = GeorefParams().min_spacing_cells
    for index, (row, col) in enumerate(coords):
        for prow, pcol in coords[index + 1:]:
            assert max(abs(row - prow), abs(col - pcol)) >= spacing


def test_core_sector_keeps_settlement_near_anchor() -> None:
    view = _view()
    result = georeference_nodes(view, ANCHOR, _nodes())
    core = GeorefParams().core_radius_cells
    anchor = view.grid.locate(*ANCHOR)
    assert anchor is not None
    homes = [item for item in result.mapping.nodes if item.node.startswith("home_")]
    for item in homes:
        cell = view.grid.locate(item.x, item.y)
        assert cell is not None
        assert max(abs(cell.row - anchor.row), abs(cell.col - anchor.col)) <= core
    assert result.summary["by_sector"].get("CORE") == len(homes) + 1  # 含祠堂


def test_soft_reference_prefers_cover_but_never_fails() -> None:
    cover = np.zeros((HEIGHT, WIDTH), dtype="uint8")
    cover[15, 29] = 40  # 唯一耕地：东扇区、核心圈外（半径 9）
    cover[5, 20] = 10  # 唯一林地：北扇区（半径 10）
    view = _view(cover=cover)
    result = georeference_nodes(view, ANCHOR, _nodes())

    field_cells = {
        view.grid.locate(item.x, item.y)
        for item in result.mapping.nodes if item.node.startswith("field_")
    }
    assert any(cell is not None and (cell.row, cell.col) == (15, 29) for cell in field_cells)
    well = next(item for item in result.mapping.nodes if item.node == "well")
    cell = view.grid.locate(well.x, well.y)
    assert cell is not None and (cell.row, cell.col) == (5, 20)

    # 无覆盖/坡度图层：退化为纯登记，仍然成功。
    bare = georeference_nodes(_view(), ANCHOR, _nodes())
    assert len(bare.mapping.nodes) == len(_nodes())


def test_slope_penalty_lowers_score() -> None:
    flat = _score("field", None, np.zeros(4), GeorefParams(), 4)
    steep = _score("field", None, np.array([0.0, 0.5, 1.0, 2.0]), GeorefParams(), 4)
    assert steep[2] < flat[0]
    assert flat.tolist() == [0.0, 0.0, 0.0, 0.0]


def test_geo_sector_override_places_node_in_outer_ring() -> None:
    nodes = _nodes() + [
        SpatialNode(
            id="hill_shrine", name="山神庙", type=NodeType.SOCIAL,
            attributes={"geo_sector": "MOUNTAIN"},
        )
    ]
    view = _view()
    result = georeference_nodes(view, ANCHOR, nodes, GeorefParams(outer_ring_cells=10))
    item = next(entry for entry in result.mapping.nodes if entry.node == "hill_shrine")
    cell = view.grid.locate(item.x, item.y)
    assert cell is not None
    anchor = view.grid.locate(*ANCHOR)
    assert max(abs(cell.row - anchor.row), abs(cell.col - anchor.col)) > 10


def test_illegal_geo_sector_is_rejected() -> None:
    nodes = _nodes() + [
        SpatialNode(
            id="sea_shrine", name="海神庙", type=NodeType.SOCIAL,
            attributes={"geo_sector": "SEA"},
        )
    ]
    with pytest.raises(ValueError, match="geo_sector"):
        georeference_nodes(_view(), ANCHOR, nodes)


def test_cursor_identity_follows_candidate_list_not_node_type() -> None:
    """2026-11-30 修复：游标键 = 偏好键 + 扇区；覆盖节点不与会类型的游标串用。"""
    assert _cursor_key("residential", "CORE") == ("residential", "CORE")
    assert _cursor_key("mountain", "MOUNTAIN") != _cursor_key("social", "MOUNTAIN")


def test_fallback_chain_is_unique_and_starts_with_primary() -> None:
    for primary in ("RESOURCE", "CORE", "MOUNTAIN", "OVERFLOW", "WATER"):
        chain = _fallback_chain(primary)
        assert chain[0] == primary
        assert len(chain) == len(set(chain))


def test_shared_preference_node_types_consume_one_ordered_list() -> None:
    """同偏好、不同类型（geo_sector 覆盖）共享候选全序：确定性且不重复。"""
    nodes = [
        SpatialNode(id="home_01", name="住宅一", type=NodeType.RESIDENTIAL),
        SpatialNode(
            id="hall", name="祠堂", type=NodeType.SOCIAL,
            attributes={"geo_sector": "CORE"},
        ),
        SpatialNode(id="home_02", name="住宅二", type=NodeType.RESIDENTIAL),
    ]
    view = _view()
    first = georeference_nodes(view, ANCHOR, nodes)
    second = georeference_nodes(view, ANCHOR, nodes)
    assert first.mapping.model_dump() == second.mapping.model_dump()

    cells = [view.grid.locate(item.x, item.y) for item in first.mapping.nodes]
    coords = [(cell.row, cell.col) for cell in cells if cell is not None]
    assert len(coords) == 3
    assert len(coords) == len(set(coords))


def test_anchor_outside_grid_is_rejected() -> None:
    with pytest.raises(ValueError, match="不在冻结网格内"):
        georeference_nodes(_view(), (10_000.0, 10_000.0), _nodes())


def test_generate_xigu_town_emits_mapping_only_with_view() -> None:
    without = generate_xigu_town(XiguGenerationConfig(seed=7))
    assert without.environment_mapping is None
    assert without.georef_summary == {}

    result = generate_xigu_town(
        XiguGenerationConfig(seed=7), environment_view=_view(), anchor_xy=ANCHOR
    )
    assert result.environment_mapping is not None
    ids = {item.node for item in result.environment_mapping.nodes}
    assert ids == {node.id for node in result.spatial.nodes}
    assert result.georef_summary["nodes"] == len(result.spatial.nodes)
    assert result.georef_summary["fallback_nodes"] >= 0


def test_generate_requires_anchor_when_view_given() -> None:
    with pytest.raises(ValueError, match="anchor_xy"):
        generate_xigu_town(XiguGenerationConfig(seed=7), environment_view=_view())
