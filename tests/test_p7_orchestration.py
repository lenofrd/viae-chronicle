"""P7 世界协调验收：统一组装、显式阶段顺序、入口不得各自维护模块清单。"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from vale.core.config_loader import LoadedConfig, load_config
from vale.core.event_log import EventLog
from vale.core.scheduler import resolve_order, run_tick
from vale.world.assembly import base_town_modules, build_world, full_modules, viz_modules
from vale.world.replay import rebuild_state
from vale.world.xigu import XiguGenerationConfig, build_xigu_agents_config, generate_xigu_town

ROOT = Path(__file__).resolve().parents[1]


def test_event_batch_is_atomic_and_preserves_standalone_writes(tmp_path):
    path = str(tmp_path / "events.db")
    log = EventLog(path)
    log.append(1, "first")
    with pytest.raises(ValueError):
        with log.batch():
            log.append(2, "discard")
            log.append(2, "")
    with log.batch():
        log.append(2, "second")
        with pytest.raises(RuntimeError):
            with log.batch():
                pytest.fail("nested transaction")
        log.append(2, "third")
    log.close()
    restored = EventLog(path)
    assert [e["event_type"] for e in restored.all()] == ["first", "second", "third"]
    restored.close()


def _xigu_config(seed: int = 20261118) -> LoadedConfig:
    base = load_config("brookvale-town-001")
    generated = generate_xigu_town(
        XiguGenerationConfig(seed=seed), base_spatial=base.spatial
    )
    return LoadedConfig(
        world=base.world,
        natural_params=base.natural_params,
        spatial=generated.spatial,
        agents=build_xigu_agents_config(generated, base.agents.tuning, base.agents),
        terrain=generated.terrain,
        resources=generated.resources,
    )


def test_full_profile_order_is_natural_then_ecology_then_wildlife_then_society_then_impact() -> None:
    world = build_world(_xigu_config(), EventLog(":memory:"), modules=full_modules(20261118))
    assert [m.name for m in resolve_order(world.modules)] == [
        "climate", "ecology", "wildlife", "agents", "tenancy_economy", "xigu_events",
    ]


def test_natural_calendar_continues_for_a_year_after_extinction():
    log = EventLog()
    world = build_world(_xigu_config(), log, modules=full_modules(20261118))
    run_tick(world)
    residents = world.state.human.agents
    assert residents
    for person in residents.values():
        person.alive = False
    first_empty_day = world.current_tick
    for _ in range(360):
        run_tick(world)
    later = log.between_ticks(first_empty_day, world.current_tick - 1)
    kinds = {event["event_type"] for event in later}
    assert not kinds.intersection({"module_error", "agent_error", "agent_action_taken",
                                   "agent_born", "market_day_summary", "seasonal_ritual",
                                   "market_day_opened", "clan_mediation_convened"})
    weather = [e["payload"] for e in later if e["event_type"] == "weather_changed"]
    assert {p["season"] for p in weather} == {"spring", "summer", "autumn", "winter"}
    assert "water_level_changed" in kinds
    assert not any(a.alive for a in residents.values())
    log.close()


def test_all_profiles_declare_phase_and_resolve() -> None:
    for modules in (full_modules(1), base_town_modules(), viz_modules(1)):
        for module in modules:
            assert isinstance(module.phase, int), module.name
        resolve_order(modules)


def test_build_world_is_strict_about_declared_dependencies() -> None:
    """统一组装入口缺依赖即失败；World 默认严格，局部夹具须显式声明例外。"""
    from vale.domains.environment.climate import ClimateModule
    from vale.domains.society.agents import AgentModule

    with pytest.raises(ValueError, match="未注册的模块 'ecology'"):
        build_world(
            _xigu_config(), EventLog(":memory:"), modules=[ClimateModule(), AgentModule()]
        )

    world = build_world(_xigu_config(), EventLog(":memory:"), modules=full_modules(1))
    assert world.allow_missing_dependencies is False


def test_base_profile_is_deterministic_for_same_seed() -> None:
    """各 profile 遵守同一随机性契约：基础聚落同 seed 事件流一致。"""
    config = load_config("brookvale-town-001")

    def dump() -> list[dict]:
        log = EventLog(":memory:")
        world = build_world(config, log, modules=base_town_modules(20261118))
        for _ in range(3):
            run_tick(world)
        return [
            {key: value for key, value in event.items() if key != "created_at"}
            for event in log.all()
        ]

    assert dump() == dump()


def test_entry_points_use_unified_assembly() -> None:
    """三个运行入口只选择 profile，不得各自 world.register(...) 维护业务模块清单。"""
    for name in ("scripts/run_xigu.py", "src/vale/cli.py", "viz/sim_worker.py"):
        source = (ROOT / name).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module == "vale.world.assembly"
            for alias in node.names
        }
        assert {"build_world"} <= imported, f"{name} 未使用统一组装入口"
        assert ".register(" not in source, f"{name} 仍在自行注册业务模块"


def test_replay_restores_all_three_domain_containers() -> None:
    config = _xigu_config()
    log = EventLog(":memory:")
    world = build_world(config, log, modules=full_modules(20261118))
    for _ in range(3):
        run_tick(world)
    events = log.all()

    first = rebuild_state(events, config).state
    second = rebuild_state(events, config).state

    assert first.human.agents and first.human.households
    assert first.environment.water_sources
    assert first.wildlife.pools
    assert first.model_dump() == second.model_dump()
