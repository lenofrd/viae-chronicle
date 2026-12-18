"""E3 植被专项测试（02-ecology-profile-and-vegetation.md §8 机制层验收）。

覆盖：可行性（Seed 引导 + 生长）、边界（承载封顶 / 耗尽）、坏配置启动报错、
渲染降级、回放投影、守恒，以及 ecology profile 无 vegetation 配置时的退化形态。
使用 P2 合成 Seed fixture（不依赖真实数据包）。
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError

from tests.test_p2_seed_loader import _build_package
from vale.config.schema.natural_params import (
    VegetationParams,
    VegetationTypeParams,
)
from vale.core.config_loader import LoadedConfig, load_config
from vale.core.event_log import EventLog
from vale.core.scheduler import run_tick
from vale.core.state import WorldState
from vale.domains.environment.state import DegradationState, TerrainCellState
from vale.domains.environment.vegetation import VegetationModule
from vale.observability.render import render_event
from vale.world.assembly import build_world, ecology_modules
from vale.world.replay import rebuild_state
from vale.world.seed_loader import RasterLayer
from vale.world.vegetation_seed import build_vegetation_catalog
from vale.world.xigu import XiguGenerationConfig, generate_xigu_town

SEED = 20261118


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------
@pytest.fixture
def seed_env(tmp_path: Path, monkeypatch):
    seed_cfg, cache_root = _build_package(tmp_path)
    monkeypatch.setenv("VALE_SEED_CACHE", str(cache_root))
    return seed_cfg, cache_root


def _default_vegetation() -> VegetationParams:
    base = load_config("brookvale-town-001")
    veg = base.natural_params.vegetation
    assert veg is not None, "样地配置必须含 vegetation 节"
    # fixture 只有 1 个映射像元：聚合阈值放宽到能形成 1 个斑块。
    aggregation = veg.aggregation.model_copy(
        update={"min_pixels": 1, "max_patches": 5}
    )
    return veg.model_copy(deep=True, update={"aggregation": aggregation})


def _with_type(veg: VegetationParams, community_type: str, **fields) -> VegetationParams:
    types = dict(veg.types)
    types[community_type] = types[community_type].model_copy(update=fields)
    return veg.model_copy(deep=True, update={"types": types})


def _build(seed_env, *, vegetation: VegetationParams | None = None,
           use_vegetation_module: bool = True):
    seed_cfg, _cache = seed_env
    base = load_config("brookvale-town-001")
    world_cfg = base.world.model_copy(update={"environment_seed": seed_cfg})
    params = base.natural_params.model_copy(
        update={"vegetation": vegetation if vegetation is not None else _default_vegetation()}
    )
    generated = generate_xigu_town(XiguGenerationConfig(seed=SEED), base_spatial=base.spatial)
    config = LoadedConfig(
        world=world_cfg,
        natural_params=params,
        spatial=base.spatial,
        agents=base.agents,
        terrain=generated.terrain,
        resources=generated.resources,
    )
    log = EventLog(":memory:")
    modules = ecology_modules(SEED, config) if use_vegetation_module else [
        module for module in ecology_modules(SEED, config) if module.name != "vegetation"
    ]
    world = build_world(config, log, modules=modules)
    return world, log, config


def _events(log, event_type: str) -> list[dict]:
    return [event for event in log.all() if event["event_type"] == event_type]


# ---------------------------------------------------------------------------
# 可行性
# ---------------------------------------------------------------------------
def test_root_zone_limits_growth_independently_of_well_gear(seed_env):
    from vale.domains.environment.vegetation import _water_factor

    world, log, config = _build(seed_env)
    run_tick(world)
    env = world.state.environment
    basin = config.natural_params.hydrology_evolution.catchment
    params = config.natural_params.vegetation
    capacity = basin.soil_capacity_mm * basin.field_capacity_fraction
    for gear in ("dry", "abundant"):
        env.irrigation_gear = gear
        for fraction in (0, 0.5, 1, 1.5):
            env.soil_water_mm = capacity * fraction
            assert _water_factor(world, params) == min(1, fraction)
        env.soil_water_mm = None
        assert _water_factor(world, params) == params.water_factor_by_gear[gear]
    log.close()


def test_patch_bootstrap_and_growth(seed_env) -> None:
    world, log, _config = _build(seed_env)
    run_tick(world)
    patches = world.state.environment.vegetation_patches
    assert len(patches) == 1
    patch = next(iter(patches.values()))
    assert patch.community_type == "herb"
    assert patch.area_px == 1
    initial = patch.biomass
    assert initial == pytest.approx(0.25 * 900.0)
    init_events = _events(log, "vegetation_patch_initialized")
    assert len(init_events) == 1 and init_events[0]["payload"]["patch_id"] == patch.patch_id

    for _ in range(5):
        run_tick(world)
    assert patch.biomass > initial, "春季满因子下草本应生长"
    assert 0.0 <= patch.cover <= 1.0
    assert patch.litter > 0.0
    grown = _events(log, "vegetation_grown")
    assert grown, "应产生生长事件"
    payload = grown[-1]["payload"]
    for key in ("amount", "stock_before", "stock_after", "factor"):
        assert key in payload
    assert payload["factor"]["climate"] > 0


def test_growth_is_capped_at_carrying_capacity(seed_env) -> None:
    veg = _with_type(_default_vegetation(), "herb", base_growth_per_day=10.0,
                     initial_biomass_per_m2=0.1)
    world, _log, _config = _build(seed_env, vegetation=veg)
    capacity = 0.6 * 900.0
    for _ in range(30):
        run_tick(world)
        patch = next(iter(world.state.environment.vegetation_patches.values()))
        assert patch.biomass <= capacity + 1e-6, "生长不得越过承载上限"
        assert patch.cover <= 1.0
        assert patch.biomass >= 0.0


def test_exhausted_patch_is_explicit(seed_env) -> None:
    veg = _with_type(_default_vegetation(), "herb", base_growth_per_day=1e-9,
                     initial_biomass_per_m2=0.01, max_biomass_per_m2=0.6)
    # 下迁后的裸地同样关闭生长，隔离「耗尽」这一条断言。
    veg = _with_type(veg, "bare", base_growth_per_day=1e-9)
    veg = veg.model_copy(deep=True, update={
        "litter_rate": {**veg.litter_rate, "herb": 0.5},
        "respiration_rate": {**veg.respiration_rate, "herb": 0.5},
    })
    world, log, _config = _build(seed_env, vegetation=veg)
    for _ in range(3):
        run_tick(world)
    patch = next(iter(world.state.environment.vegetation_patches.values()))
    assert patch.biomass == pytest.approx(0.0)
    assert patch.cover == pytest.approx(0.0)
    degraded = _events(log, "vegetation_degraded")
    assert any(event["payload"]["to"] == DegradationState.EXHAUSTED.value for event in degraded)


def test_multi_class_patches_keep_original_class_and_anchor() -> None:
    """回归：多类别同时存在时，每个斑块保留自己的 WorldCover 类别与演替锚点。

    曾出现缺陷：转换器第二循环复用上一个循环遗留的 ``cls``，使所有斑块的
    ``initial_class`` 被最后一个连通域的类别覆盖（森林锚点随之全部错位）。
    """
    cover = np.zeros((4, 8), dtype="uint8")
    mask = np.zeros((4, 8), dtype="uint8")
    for col in (1, 2, 3):
        mask[1, col] = 1
        cover[1, col] = 10  # 草本：3 像元
    for col in (1, 2):
        mask[2, col] = 1
        cover[2, col] = 30  # 针叶林：2 像元（扫描序第二）
    for col in (1, 2):
        mask[3, col] = 1
        cover[3, col] = 20  # 灌木：2 像元（扫描序最后）
    view = SimpleNamespace(
        rasters={
            "worldcover": RasterLayer(
                "worldcover", "uint8", 0, cover, int((cover == 0).sum())
            ),
            "sim_extent_mask": RasterLayer(
                "sim_extent_mask", "uint8", None, mask, int((mask == 0).sum())
            ),
        }
    )
    veg = _default_vegetation()
    catalog = build_vegetation_catalog(view, veg)

    by_id = {patch.patch_id: patch for patch in catalog.patches}
    assert set(by_id) == {"veg-010-000", "veg-030-001", "veg-020-002"}
    # 每个斑块保留自己的原始类别（不是循环遗留的最后一个类别）。
    assert {pid: patch.initial_class for pid, patch in by_id.items()} == {
        "veg-010-000": 10,
        "veg-030-001": 30,
        "veg-020-002": 20,
    }
    assert {pid: patch.community_type for pid, patch in by_id.items()} == {
        "veg-010-000": "herb",
        "veg-030-001": "conifer",
        "veg-020-002": "shrub",
    }
    assert list(by_id["veg-010-000"].neighbors) == ["veg-030-001"]
    assert set(by_id["veg-030-001"].neighbors) == {"veg-010-000", "veg-020-002"}

    # 演替森林锚点按各斑块自身类别确定：针叶林斑块锚 conifer；
    # 草本/灌木（非森林出身）取配置默认 forest_anchor_default。
    state = WorldState()
    state.environment.terrain_cells["t:0:0"] = TerrainCellState(
        cell_id="t:0:0", x=0, y=0, terrain="flat", elevation=0.0,
        slope=0.0, flood_risk=0.0, soil_fertility=0.5,
    )
    world = SimpleNamespace(
        config=SimpleNamespace(natural_params=SimpleNamespace(vegetation=veg)),
        state=state,
        event_log=EventLog(":memory:"),
        current_tick=1,
        vegetation_catalog=catalog,
    )
    module = VegetationModule()
    module.step(world)
    assert module._forest_anchor == {
        "veg-010-000": veg.forest_anchor_default,
        "veg-030-001": "conifer",
        "veg-020-002": veg.forest_anchor_default,
    }
    assert len(_events(world.event_log, "vegetation_patch_initialized")) == 3


def test_ecology_profile_without_vegetation_config(seed_env) -> None:
    base = load_config("brookvale-town-001")
    params = base.natural_params.model_copy(update={"vegetation": None})
    names = {module.name for module in ecology_modules(SEED, params)}
    assert names == {"climate", "ecology", "wildlife"}


# ---------------------------------------------------------------------------
# 坏配置：启动即报错
# ---------------------------------------------------------------------------
def test_bad_vegetation_config_is_rejected() -> None:
    veg = _default_vegetation()

    # 季节表缺项
    with pytest.raises(ValidationError):
        VegetationParams.model_validate(
            {**veg.model_dump(), "season_weight": {"spring": 1.0}}
        )

    # 阈值倒序（下迁 >= 上迁）
    bad_types = dict(veg.types)
    bad_types["herb"] = bad_types["herb"].model_copy(
        update={"succession_down_threshold_ratio": 0.9}
    )
    with pytest.raises(ValidationError):
        VegetationParams.model_validate({**veg.model_dump(), "types": bad_types})

    # 空类型表
    with pytest.raises(ValidationError):
        VegetationParams.model_validate({**veg.model_dump(), "types": {}})

    # 类别映射引用未知群落类型
    bad_agg = veg.aggregation.model_copy(update={"worldcover_map": {10: "fern"}})
    with pytest.raises(ValidationError):
        VegetationParams.model_validate(
            {**veg.model_dump(mode="json"), "aggregation": bad_agg.model_dump(mode="json")}
        )

    # 负生长率
    with pytest.raises(ValidationError):
        VegetationTypeParams.model_validate(
            {**veg.types["herb"].model_dump(), "base_growth_per_day": -0.1}
        )


def test_vegetation_module_without_seed_fails_closed(seed_env) -> None:
    base = load_config("brookvale-town-001")
    world_cfg = base.world.model_copy(update={"environment_seed": None})
    params = base.natural_params.model_copy(update={"vegetation": _default_vegetation()})
    config = LoadedConfig(
        world=world_cfg,
        natural_params=params,
        spatial=base.spatial,
        agents=base.agents,
        terrain=base.terrain,
        resources=base.resources,
    )
    with pytest.raises(ValueError, match="environment_seed"):
        build_world(config, EventLog(":memory:"), modules=[VegetationModule()])


# ---------------------------------------------------------------------------
# 渲染降级
# ---------------------------------------------------------------------------
def test_render_vegetation_events_degrades_gracefully() -> None:
    good = {
        "id": 1,
        "tick": 1,
        "event_type": "vegetation_grown",
        "payload": {"patch_id": "veg-010-000", "amount": 5.0, "stock_after": 100.0},
    }
    result = render_event(good)
    assert result.degraded is False
    assert "veg-010-000" in result.text

    for event_type in (
        "vegetation_patch_initialized",
        "vegetation_grown",
        "vegetation_litter_fallen",
        "vegetation_degraded",
        "vegetation_recovered",
        "vegetation_succession",
        "vegetation_colonized",
    ):
        bad = {"id": 2, "tick": 1, "event_type": event_type, "payload": {}}
        degraded = render_event(bad)
        assert degraded.degraded is True, f"{event_type} 缺字段应标记降级而不抛出"
        assert degraded.reason == "missing_vegetation_field"


# ---------------------------------------------------------------------------
# 回放投影 + 守恒
# ---------------------------------------------------------------------------
def test_replay_restores_vegetation_state(seed_env) -> None:
    world, log, config = _build(seed_env)
    for _ in range(6):
        run_tick(world)
    live = world.state.environment.vegetation_patches
    replayed = rebuild_state(log.all(), config).state.environment.vegetation_patches
    assert set(replayed) == set(live)
    for patch_id, patch in live.items():
        rebuilt = replayed[patch_id]
        assert rebuilt.community_type == patch.community_type
        assert rebuilt.degradation_state == patch.degradation_state
        assert rebuilt.biomass == pytest.approx(patch.biomass)
        assert rebuilt.cover == pytest.approx(patch.cover)
        assert rebuilt.litter == pytest.approx(patch.litter)


def test_biomass_conservation_per_patch(seed_env) -> None:
    world, log, _config = _build(seed_env)
    for _ in range(12):
        run_tick(world)
    patches = world.state.environment.vegetation_patches
    initial: dict[str, float] = {}
    gained: dict[str, float] = defaultdict(float)
    lost: dict[str, float] = defaultdict(float)
    transferred: dict[str, float] = defaultdict(float)
    for event in log.all():
        payload = event["payload"]
        event_type = event["event_type"]
        if event_type == "vegetation_patch_initialized":
            initial[payload["patch_id"]] = float(payload["biomass"])
        elif event_type == "vegetation_grown":
            gained[payload["patch_id"]] += float(payload["amount"])
        elif event_type == "vegetation_litter_fallen":
            lost[payload["patch_id"]] += float(payload["litter_amount"]) + float(
                payload["respiration_amount"]
            )
        elif event_type == "vegetation_colonized":
            amount = float(payload["amount"])
            transferred[payload["source_patch"]] -= amount
            transferred[payload["target_patch"]] += amount
    for patch_id, patch in patches.items():
        expected = (
            initial[patch_id] + gained[patch_id] - lost[patch_id] + transferred[patch_id]
        )
        assert patch.biomass == pytest.approx(expected, rel=1e-6, abs=1e-6), patch_id
        assert patch.biomass >= 0.0 and patch.litter >= 0.0
