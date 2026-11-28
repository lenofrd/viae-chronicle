"""E2 Simulation LOD 契约验收（ADR 010 §2.2；裁决见 lod/00-overview.md §9）。

覆盖：三档可表达、粗档不冻结、转换守恒、确定性、缺省零影响、
坏配置启动即报错、事件渲染、事件流回放、BudgetHint 透传。
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from vale.config.schema.lod import LodConfig
from vale.core.config_loader import LoadedConfig, load_config
from vale.core.event_log import EventLog
from vale.core.lod import (
    DetailTier,
    LodManager,
    LodModule,
    LodProjection,
    ManualPolicy,
    SubjectRef,
    UniformPolicy,
)
from vale.core.replay import ProjectionBase, ReplayEngine
from vale.core.scheduler import resolve_order, run_tick
from vale.core.world import PHASE_LOD, PHASE_NATURAL, World
from vale.observability.render import render_event
from vale.world.assembly import base_town_modules, build_world, lod_module
from vale.world.replay import rebuild_state


def _world_with_lod(manager: LodManager) -> tuple[World, EventLog]:
    log = EventLog(":memory:")
    world = World("lod-fixture", log, start_tick=0)
    world.register(LodModule(manager))
    return world, log


def _manual(assignments: dict[SubjectRef, DetailTier], default=DetailTier.NORMAL):
    return ManualPolicy(assignments=assignments, default_tier=default)


# ---------------------------------------------------------------------------
# 一、三档可表达 + 粗档不冻结
# ---------------------------------------------------------------------------


def test_three_tiers_are_expressible_in_config_and_kernel() -> None:
    assert {tier.value for tier in DetailTier} == {"fine", "normal", "coarse"}
    for tier in ("fine", "normal", "coarse"):
        config = LodConfig(policy="manual", assignments=[{"subjects": ["wildlife:deer"], "tier": tier}])
        assert config.assignments[0].tier.value == tier


def test_coarse_tier_is_not_a_freeze() -> None:
    """粗档只改档位语义，内核不下发停摆：粗档主体仍每 tick 被求值、档位维持。"""
    deer = SubjectRef("wildlife", "deer")
    manager = LodManager(_manual({deer: DetailTier.COARSE}))
    manager.register("wildlife", "deer")
    world, log = _world_with_lod(manager)
    for _ in range(3):
        run_tick(world)
    assert manager.tier_of(deer) is DetailTier.COARSE
    assert log.by_type("lod_tier_changed") == []  # 首轮基线 + 无变化 = 不发事件


# ---------------------------------------------------------------------------
# 二、转换守恒：档位变化不改领域状态树
# ---------------------------------------------------------------------------


def test_transition_leaves_domain_state_untouched() -> None:
    deer = SubjectRef("wildlife", "deer")
    assignments = {deer: DetailTier.FINE}
    manager = LodManager(_manual(assignments))
    manager.register("wildlife", "deer")
    world, log = _world_with_lod(manager)

    run_tick(world)
    before = world.state.model_dump()
    assignments[deer] = DetailTier.COARSE  # 下一轮策略改变
    run_tick(world)

    assert manager.tier_of("wildlife:deer") is DetailTier.COARSE
    assert world.state.model_dump() == before
    assert len(log.by_type("lod_tier_changed")) == 1


def test_first_evaluation_emits_nothing_and_only_changes_emit() -> None:
    deer = SubjectRef("wildlife", "deer")
    fox = SubjectRef("wildlife", "fox")
    assignments = {deer: DetailTier.NORMAL, fox: DetailTier.NORMAL}
    manager = LodManager(_manual(assignments))
    manager.register("wildlife", "deer")
    manager.register("wildlife", "fox")
    world, log = _world_with_lod(manager)

    run_tick(world)
    assert log.by_type("lod_tier_changed") == []  # 首轮只建基线

    assignments[fox] = DetailTier.COARSE
    assignments[deer] = DetailTier.FINE
    run_tick(world)
    events = log.by_type("lod_tier_changed")
    # 同一 tick 两个变化各发一次，按主体全序（deer < fox）。
    assert [e["payload"]["subject"] for e in events] == ["wildlife:deer", "wildlife:fox"]
    assert all(e["payload"]["cause"] == "policy" for e in events)
    assert all(e["tick"] == 1 for e in events)


# ---------------------------------------------------------------------------
# 三、确定性
# ---------------------------------------------------------------------------


def test_same_inputs_produce_identical_transition_sequence() -> None:
    def run() -> list[dict]:
        deer = SubjectRef("wildlife", "deer")
        assignments = {deer: DetailTier.FINE}
        manager = LodManager(_manual(assignments))
        manager.register("wildlife", "deer")
        world, log = _world_with_lod(manager)
        run_tick(world)
        assignments[deer] = DetailTier.COARSE
        run_tick(world)
        return [e["payload"] for e in log.by_type("lod_tier_changed")]

    assert run() == run()


def test_budget_hint_is_passed_through_to_policy() -> None:
    seen: list[dict] = []

    class RecordingPolicy:
        name = "recording"

        def evaluate(self, ctx):
            seen.append(dict(ctx.budget))
            return {subject: DetailTier.NORMAL for subject in ctx.subjects}

    manager = LodManager(RecordingPolicy(), budget={"wildlife": 2})
    manager.register("wildlife", "deer")
    manager.evaluate(0)
    assert seen == [{"wildlife": 2}]
    manager.evaluate(1)
    assert seen[-1] == {"wildlife": 2}


def test_invalid_budget_and_policy_are_rejected() -> None:
    with pytest.raises(ValueError, match="budget"):
        LodManager(UniformPolicy(), budget={"wildlife": -1})
    with pytest.raises(ValueError, match="LodPolicy"):
        LodManager(object())
    manager = LodManager(UniformPolicy())
    manager.register("wildlife", "deer")
    with pytest.raises(KeyError):
        manager.tier_of("wildlife:deer")  # 尚未求值即报错，不猜默认档


def test_policy_result_must_match_registered_subjects() -> None:
    class ExtraPolicy:
        name = "extra"

        def evaluate(self, ctx):
            return {SubjectRef("wildlife", "ghost"): DetailTier.FINE}

    manager = LodManager(ExtraPolicy())
    manager.register("wildlife", "deer")
    with pytest.raises(ValueError, match="不一致"):
        manager.evaluate(0)


# ---------------------------------------------------------------------------
# 四、缺省零影响
# ---------------------------------------------------------------------------


def test_world_without_lod_section_registers_no_lod_module() -> None:
    config = load_config("brookvale-town-001")
    assert config.world.lod is None
    assert lod_module(config) is None

    world = build_world(config, EventLog(":memory:"), modules=base_town_modules(1))
    assert [m.name for m in resolve_order(world.modules)] == ["climate", "ecology", "agents"]


def test_lod_phase_precedes_all_domains() -> None:
    assert PHASE_LOD < PHASE_NATURAL


# ---------------------------------------------------------------------------
# 五、坏配置启动即报错
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "data",
    [
        {"policy": "adaptive"},  # 未知 policy（自适应策略本轮 deferred）
        {"policy": "uniform", "default_tier": "ultra"},  # 非法档位
        {"policy": "manual", "assignments": [{"subjects": ["deer"], "tier": "fine"}]},  # 缺域
        {"policy": "manual", "assignments": [{"subjects": ["wildlife:"], "tier": "fine"}]},
        {
            "policy": "uniform",
            "assignments": [{"subjects": ["wildlife:deer"], "tier": "fine"}],
        },  # uniform 不带 assignments
        {
            "policy": "manual",
            "assignments": [
                {"subjects": ["wildlife:deer"], "tier": "fine"},
                {"subjects": ["wildlife:deer"], "tier": "coarse"},
            ],
        },  # 重复指派
        {"policy": "uniform", "unknown_key": 1},  # 多余键
    ],
)
def test_bad_lod_config_fails_at_load(data: dict) -> None:
    with pytest.raises(ValidationError):
        LodConfig(**data)


def test_manual_lod_config_reaches_assembly() -> None:
    base = load_config("brookvale-town-001")
    world_cfg = base.world.model_copy(
        update={
            "lod": LodConfig(
                policy="manual",
                default_tier="normal",
                assignments=[{"subjects": ["wildlife:deer"], "tier": "fine"}],
            )
        }
    )
    config = LoadedConfig(
        world=world_cfg,
        natural_params=base.natural_params,
        spatial=base.spatial,
        agents=base.agents,
        terrain=base.terrain,
        resources=base.resources,
    )
    world = build_world(config, EventLog(":memory:"), modules=base_town_modules(1))
    names = [m.name for m in resolve_order(world.modules)]
    assert names[0] == "lod"
    module = next(m for m in world.modules if m.name == "lod")
    assert module.manager.policy_name == "manual"


# ---------------------------------------------------------------------------
# 六、渲染与回放
# ---------------------------------------------------------------------------


def test_render_lod_tier_changed() -> None:
    evt = {
        "event_type": "lod_tier_changed",
        "payload": {
            "subject": "wildlife:deer",
            "domain": "wildlife",
            "subject_id": "deer",
            "old_tier": "fine",
            "new_tier": "coarse",
            "cause": "policy",
        },
    }
    result = render_event(evt)
    assert result.degraded is False
    assert "wildlife:deer" in result.text
    assert "精细" in result.text and "粗略" in result.text


def test_render_lod_tier_changed_degrades_without_crash() -> None:
    result = render_event({"event_type": "lod_tier_changed", "payload": {"subject": "wildlife:deer"}})
    assert result.degraded is True


def test_replay_rebuilds_lod_tiers_and_ignores_no_events() -> None:
    deer = SubjectRef("wildlife", "deer")
    assignments = {deer: DetailTier.FINE}
    manager = LodManager(_manual(assignments))
    manager.register("wildlife", "deer")
    world, log = _world_with_lod(manager)
    run_tick(world)
    assignments[deer] = DetailTier.COARSE
    run_tick(world)

    config = load_config("brookvale-town-001")
    result = rebuild_state(log.all(), config)
    assert result.ignored_events.get("lod_tier_changed") is None
    assert result.lod_tiers == {"wildlife:deer": "coarse"}


def test_lod_projection_is_a_projection_base() -> None:
    engine = ReplayEngine(load_config("brookvale-town-001"), start_tick=0)
    engine.register(LodProjection())
    assert isinstance(LodProjection(), ProjectionBase)
    engine.replay(
        [
            {
                "tick": 0,
                "event_type": "lod_tier_changed",
                "payload": {"subject": "wildlife:deer", "new_tier": "fine"},
            },
            {
                "tick": 1,
                "event_type": "lod_tier_changed",
                "payload": {"subject": "wildlife:deer", "new_tier": "bogus"},
            },
        ]
    )
    assert engine.lod_tiers == {"wildlife:deer": "fine"}
