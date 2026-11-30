"""P3 第二轮验收：SpatialNode ↔ Cell 显式登记（老板 2026-11-28 裁决方向 1）。

口径：登记式绑定，Albers 米坐标；装配期只校验节点身份与网格界内，
Mask 一致性在查询层判定（Mask 外绑定可存在但查询返回 None/False）。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from tests.test_p2_seed_loader import _build_package
from vale.config.schema.environment_mapping import EnvironmentMappingConfig
from vale.contracts.queries import EnvironmentQuery
from vale.core.config_loader import LoadedConfig, load_config
from vale.core.event_log import EventLog
from vale.world.assembly import build_world

# fixture 网格：8×6，30 m，transform=(30,0,1000,0,-30,2000)。
CELL_2_3 = (1105.0, 1925.0)  # DEM=12.5，Mask 内
CELL_2_2 = (1075.0, 1925.0)  # DEM=0.0，Mask 内
CELL_0_0 = (1015.0, 1985.0)  # Mask 外


def _config(seed, mapping):
    base = load_config("brookvale-town-001")
    world_cfg = base.world.model_copy(
        update={"environment_seed": seed, "environment_mapping": mapping}
    )
    return LoadedConfig(
        world=world_cfg,
        natural_params=base.natural_params,
        spatial=base.spatial,
        agents=base.agents,
        terrain=base.terrain,
        resources=base.resources,
    )


def _node_ids() -> list[str]:
    return [node.id for node in load_config("brookvale-town-001").spatial.nodes]


def _mapping(*pairs: tuple[str, tuple[float, float]]) -> EnvironmentMappingConfig:
    return EnvironmentMappingConfig(
        nodes=[{"node": node, "x": x, "y": y} for node, (x, y) in pairs]
    )


def test_mapping_binds_nodes_to_cells(tmp_path: Path, monkeypatch) -> None:
    seed, cache_root = _build_package(tmp_path)
    monkeypatch.setenv("VALE_SEED_CACHE", str(cache_root))
    first, second = _node_ids()[:2]
    world = build_world(
        _config(seed, _mapping((first, CELL_2_3), (second, CELL_2_2))),
        EventLog(":memory:"),
        modules=[],
    )

    assert world.grid_binding is not None
    cell = EnvironmentQuery.cell_of(world, first)
    assert cell is not None and (cell.row, cell.col) == (2, 3)
    assert EnvironmentQuery.elevation_at_node(world, first) == 12.5
    assert EnvironmentQuery.elevation_at_node(world, second) == 0.0
    assert EnvironmentQuery.in_sim_extent_node(world, first) is True
    assert EnvironmentQuery.cell_of(world, "ghost") is None


def test_mapping_rejects_out_of_grid_coordinates(tmp_path: Path) -> None:
    seed, _root = _build_package(tmp_path)
    node = _node_ids()[0]
    with pytest.raises(ValueError, match="网格外"):
        build_world(
            _config(seed, _mapping((node, (10_000.0, 10_000.0)))),
            EventLog(":memory:"),
            modules=[],
        )


def test_mapping_rejects_unknown_node(tmp_path: Path) -> None:
    seed, _root = _build_package(tmp_path)
    with pytest.raises(ValueError, match="未在 spatial-units 登记"):
        build_world(
            _config(seed, _mapping(("ghost", CELL_2_3))),
            EventLog(":memory:"),
            modules=[],
        )


def test_mapping_requires_seed_grid_contract() -> None:
    node = _node_ids()[0]
    with pytest.raises(ValueError, match="environment_seed"):
        build_world(
            _config(None, _mapping((node, CELL_2_3))),
            EventLog(":memory:"),
            modules=[],
        )


def test_duplicate_node_in_config_is_rejected() -> None:
    node = _node_ids()[0]
    with pytest.raises(ValidationError, match="重复登记"):
        _mapping((node, CELL_2_3), (node, CELL_2_2))


def test_no_mapping_section_keeps_previous_behavior() -> None:
    world = build_world(
        load_config("brookvale-town-001"), EventLog(":memory:"), modules=[]
    )
    assert getattr(world, "grid_binding", None) is None
    assert EnvironmentQuery.cell_of(world, _node_ids()[0]) is None
    assert EnvironmentQuery.in_sim_extent_node(world, _node_ids()[0]) is False


def test_masked_cell_binding_exists_but_queries_return_none(tmp_path: Path, monkeypatch) -> None:
    seed, cache_root = _build_package(tmp_path)
    monkeypatch.setenv("VALE_SEED_CACHE", str(cache_root))
    node = _node_ids()[0]
    world = build_world(
        _config(seed, _mapping((node, CELL_0_0))), EventLog(":memory:"), modules=[]
    )
    assert EnvironmentQuery.cell_of(world, node) is not None  # 界内即登记
    assert EnvironmentQuery.in_sim_extent_node(world, node) is False  # Mask 外
    assert EnvironmentQuery.elevation_at_node(world, node) is None


def test_mapping_does_not_read_seed_files_at_build_time(tmp_path: Path) -> None:
    seed, _cache_root = _build_package(tmp_path)
    node = _node_ids()[0]
    world = build_world(
        _config(seed, _mapping((node, CELL_2_3))), EventLog(":memory:"), modules=[]
    )
    assert world.grid_binding is not None
    assert world.environment_seed_source.loaded is False
