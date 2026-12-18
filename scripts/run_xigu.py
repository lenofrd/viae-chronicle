"""Run a deterministic, generated 溪谷镇 simulation.

Usage: python scripts/run_xigu.py 360
"""
from __future__ import annotations
import argparse
import json
import os
import sys
import tempfile
from collections import Counter

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)

from vale.core.config_loader import LoadedConfig, load_config
from vale.core.event_log import EventLog
from vale.core.scheduler import run_tick
from vale.world.assembly import build_world, full_modules
from vale.world.seed_loader import LazyEnvironmentSeed, SeedLoadError
from vale.world.xigu import XiguGenerationConfig, build_xigu_agents_config, generate_xigu_town


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("days", type=int, nargs="?", default=360)
    parser.add_argument("--seed", type=int, default=20261118)
    parser.add_argument("--output", help="新建运行目录，禁止覆盖既有存档")
    args = parser.parse_args()
    base = load_config("brookvale-town-001")

    # P3 第三轮：Seed 只作参考数据库；能读则生成节点坐标，读不到不影响世界生成。
    seed_view = None
    seed_cfg = base.world.environment_seed
    if seed_cfg is not None:
        try:
            seed_view = LazyEnvironmentSeed(base.world.world_id, seed_cfg).get()
        except SeedLoadError as exc:
            print(f"[warn] Environment Seed 加载失败，本次不生成节点坐标：{exc}", file=sys.stderr)
    anchor_xy = tuple(seed_cfg.anchor.albers_xy) if seed_cfg is not None else None

    generated = generate_xigu_town(
        XiguGenerationConfig(seed=args.seed),
        base_spatial=base.spatial,
        environment_view=seed_view,
        anchor_xy=anchor_xy,
    )
    world_cfg = base.world
    if generated.environment_mapping is not None:
        world_cfg = base.world.model_copy(
            update={"environment_mapping": generated.environment_mapping}
        )
    config = LoadedConfig(
        world=world_cfg,
        natural_params=base.natural_params,
        spatial=generated.spatial,
        agents=build_xigu_agents_config(generated, base.agents.tuning, base.agents),
        terrain=generated.terrain,
        resources=generated.resources,
        wildlife_params=base.wildlife_params if seed_view is not None else None,
    )
    if args.output:
        db_dir = args.output
        os.makedirs(db_dir, exist_ok=False)
    else:
        parent = os.path.join(ROOT, ".check")
        os.makedirs(parent, exist_ok=True)
        db_dir = tempfile.mkdtemp(prefix="xigu-", dir=parent)
    db_path = os.path.join(db_dir, "events.db")
    log = EventLog(db_path)
    modules = full_modules(args.seed, config if seed_view is not None else None)
    world = build_world(config, log, modules=modules)
    initial_population = len(config.agents.agents)
    for _ in range(args.days):
        with log.batch():
            run_tick(world)
    births = log.by_type("agent_born")
    deaths = log.by_type("agent_died")
    first_death = min(deaths, key=lambda e: e["tick"]) if deaths else None
    early_actions = Counter()
    initial_grain = round(sum(
        float((e["payload"].get("assets") or {}).get("grain", 0.0))
        for e in log.by_type("household_registered")
    ), 2)
    born_ids = {e["payload"].get("agent_id") for e in births}
    descendant_workers = set()
    for tick, raw in log.conn.execute(
        "SELECT tick, payload FROM events WHERE event_type='agent_action_taken' ORDER BY id"
    ):
        action = json.loads(raw)
        if tick <= 30:
            early_actions[action["action"]] += 1
        if action["agent_id"] in born_ids and action["action"] in {"farm", "harvest", "fish", "hunt", "weave"}:
            descendant_workers.add(action["agent_id"])
    report = {
        "days": args.days,
        "georef": generated.georef_summary,
        "initial_population": initial_population,
        "final_population": sum(1 for a in world.state.human.agents.values() if a.alive),
        "births": len(births),
        "deaths": len(deaths),
        "deaths_by_cause": dict(Counter(e["payload"].get("cause", "unknown") for e in deaths)),
        "first_death_tick": first_death["tick"] if first_death else None,
        "first_death": first_death["payload"] if first_death else None,
        "initial_grain_from_registration": initial_grain,
        "actions_first_30_days": dict(early_actions),
        "descendants_at_work": len(descendant_workers),
        "agent_errors": len(log.by_type("agent_error")),
        "module_errors": len(log.by_type("module_error")),
        "modules": [module.name for module in modules],
        "food_stock": {
            field: round(sum(float(getattr(h, field)) for h in world.state.human.households.values()), 2)
            for field in ("grain", "vegetable", "meat", "fish")
        },
    }
    print("溪谷镇长期模拟诊断：")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"事件库：{db_path}")
    log.close()
    if report["agent_errors"] or report["module_errors"]:
        raise RuntimeError("运行存在错误，保留事件库供复核")


if __name__ == "__main__":
    main()
