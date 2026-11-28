"""P3 首轮验收：Environment Seed 静态场接线 + 只读查询契约。

裁决（2026-11-27）：静态场闭环；world 旁挂只读视图（不进 WorldState）；
本轮不做 SpatialNode ↔ Cell 映射。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_p2_seed_loader import _build_package
from vale.contracts.queries import EnvironmentQuery
from vale.core.config_loader import LoadedConfig, load_config
from vale.core.event_log import EventLog
from vale.world.assembly import build_world
from vale.world.seed_loader import SeedLoadError


def _world_with_seed(tmp_path: Path, seed, *, use_seed: bool = True):
    base = load_config("brookvale-town-001")
    world_cfg = base.world.model_copy(
        update={"environment_seed": seed if use_seed else None}
    )
    config = LoadedConfig(
        world=world_cfg,
        natural_params=base.natural_params,
        spatial=base.spatial,
        agents=base.agents,
        terrain=base.terrain,
        resources=base.resources,
    )
    return build_world(config, EventLog(":memory:"), modules=[])


def _setup(tmp_path: Path, monkeypatch) -> tuple:
    seed, cache_root = _build_package(tmp_path)
    monkeypatch.setenv("VALE_SEED_CACHE", str(cache_root))
    world = _world_with_seed(tmp_path, seed)
    return world, seed, cache_root


def test_build_world_wires_lazy_source_without_reading_files(tmp_path: Path, monkeypatch) -> None:
    world, _seed, cache_root = _setup(tmp_path, monkeypatch)
    source = world.environment_seed_source
    assert source is not None and source.loaded is False  # 构建世界不读外部数据

    view = EnvironmentQuery.environment_seed(world)
    assert source.loaded is True
    assert view.seed_id == "env-seed-fixture-v1"
    assert EnvironmentQuery.environment_seed(world) is view  # 复用同一视图


def test_queries_read_seed_values_at_albers_coordinates(tmp_path: Path, monkeypatch) -> None:
    world, _seed, _root = _setup(tmp_path, monkeypatch)
    view = EnvironmentQuery.environment_seed(world)
    x, y = view.grid.cell_center(2, 3)
    assert EnvironmentQuery.elevation_at(world, x, y) == 12.5
    x, y = view.grid.cell_center(2, 2)
    assert EnvironmentQuery.elevation_at(world, x, y) == 0.0  # 真实零值不是缺失
    x, y = view.grid.cell_center(1, 2)
    assert EnvironmentQuery.land_cover_at(world, x, y) == 10.0
    assert EnvironmentQuery.tpi_at(world, x, y, scale_m=300) == 5.0


def test_queries_return_none_for_nodata_masked_or_outside(tmp_path: Path, monkeypatch) -> None:
    world, _seed, _root = _setup(tmp_path, monkeypatch)
    view = EnvironmentQuery.environment_seed(world)
    x, y = view.grid.cell_center(1, 1)
    assert EnvironmentQuery.elevation_at(world, x, y) is None  # Mask 内 NoData，不当 0
    x, y = view.grid.cell_center(0, 0)
    assert EnvironmentQuery.elevation_at(world, x, y) is None  # Mask 外
    assert EnvironmentQuery.elevation_at(world, 10_000.0, 10_000.0) is None  # 网格外
    # 未在 fixture 中冻结的资产：显式返回 None（不虚构）。
    x, y = view.grid.cell_center(1, 2)
    assert EnvironmentQuery.slope_at(world, x, y) is None
    assert EnvironmentQuery.aspect_at(world, x, y) is None
    assert EnvironmentQuery.tpi_at(world, x, y, scale_m=1000) is None


def test_simulation_extent_follows_mask(tmp_path: Path, monkeypatch) -> None:
    world, _seed, _root = _setup(tmp_path, monkeypatch)
    view = EnvironmentQuery.environment_seed(world)
    assert EnvironmentQuery.in_sim_extent(world, *view.grid.cell_center(1, 1)) is True
    assert EnvironmentQuery.in_sim_extent(world, *view.grid.cell_center(0, 0)) is False
    assert EnvironmentQuery.in_sim_extent(world, 10_000.0, 10_000.0) is False


def test_world_without_seed_config_returns_none(tmp_path: Path, monkeypatch) -> None:
    seed, cache_root = _build_package(tmp_path)
    monkeypatch.setenv("VALE_SEED_CACHE", str(cache_root))
    world = _world_with_seed(tmp_path, seed, use_seed=False)
    assert getattr(world, "environment_seed_source", None) is None
    assert EnvironmentQuery.environment_seed(world) is None
    assert EnvironmentQuery.elevation_at(world, 0.0, 0.0) is None
    assert EnvironmentQuery.in_sim_extent(world, 0.0, 0.0) is False


def test_tpi_scale_is_validated(tmp_path: Path, monkeypatch) -> None:
    world, _seed, _root = _setup(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="300/1000/3000"):
        EnvironmentQuery.tpi_at(world, 0.0, 0.0, scale_m=250)


def test_seed_load_failure_is_fail_closed_at_query(tmp_path: Path, monkeypatch) -> None:
    world, _seed, cache_root = _setup(tmp_path, monkeypatch)
    dem = cache_root / "env_seed_fixture" / "dem.tif"
    dem.write_bytes(dem.read_bytes() + b"\x00")
    with pytest.raises(SeedLoadError) as excinfo:
        EnvironmentQuery.environment_seed(world)
    assert excinfo.value.code == "seed_contract"
    assert world.environment_seed_source.loaded is False  # 失败不缓存半成品
    with pytest.raises(SeedLoadError):
        EnvironmentQuery.environment_seed(world)
