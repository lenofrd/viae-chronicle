"""隔离实验：比较常规规则与无运输成本的提前互济。只用内存库，不生成正式存档。"""
import argparse
from collections import Counter
import json
import math

from vale.core.config_loader import LoadedConfig, load_config
from vale.core.event_log import EventLog
from vale.core.scheduler import run_tick
from vale.domains.society.agents import AgentModule
from vale.domains.society.agents.demographics import age_years
from vale.domains.society.households import household_members, living_households
from vale.world.assembly import build_world, full_modules
from vale.world.seed_loader import load_environment_seed
from vale.world.xigu import XiguGenerationConfig, build_xigu_agents_config, generate_xigu_town


def town(seed):
    base = load_config("brookvale-town-001")
    cfg = base.world.environment_seed
    view = load_environment_seed(base.world.world_id, cfg)
    generated = generate_xigu_town(
        XiguGenerationConfig(seed=seed), base_spatial=base.spatial,
        environment_view=view, anchor_xy=tuple(cfg.anchor.albers_xy),
    )
    world = base.world.model_copy(update={"environment_mapping": generated.environment_mapping})
    return LoadedConfig(
        world, base.natural_params, generated.spatial,
        build_xigu_agents_config(generated, base.agents.tuning, base.agents),
        generated.terrain, generated.resources, base.wildlife_params,
    )


def redistribute(homes, need, fields):
    """按百分之一单位结算。低于四天的户补到十二天，供给户保留至少四十五天。"""
    def stock(h):
        return sum(round(getattr(h, f) * 100) for f in fields)

    ordered = sorted(homes, key=lambda h: (stock(h) / need[h.household_id], h.household_id))
    moved = 0
    for dst in ordered:
        daily = need[dst.household_id]
        if stock(dst) >= 4 * daily:
            break
        missing = math.ceil(12 * daily) - stock(dst)
        for src in reversed(ordered):
            spare = stock(src) - math.ceil(45 * need[src.household_id])
            if spare <= 0 or src is dst:
                continue
            for field in fields:
                available = round(getattr(src, field) * 100)
                amount = min(missing, spare, available)
                if amount > 0:
                    setattr(src, field, (available - amount) / 100)
                    setattr(dst, field, (round(getattr(dst, field) * 100) + amount) / 100)
                    moved += amount
                    missing -= amount
                    spare -= amount
            if not missing:
                break
    return moved


def simulate(seed, days, share, *, policy=None):
    config = town(seed)
    log = EventLog()
    modules = full_modules(seed)
    world = build_world(config, log, modules=modules)
    agent = next(m for m in modules if isinstance(m, AgentModule))
    original = agent.step
    tuning = config.agents.tuning
    phys = tuning.physiology
    fields = phys.food_fields
    stats = Counter()
    snapshots = {}

    def observe(w):
        homes = living_households(w)
        if not homes and policy is not None:
            policy(w, homes, {})
        if homes:
            need = {}
            for h in homes:
                shares = sum(
                    tuning.consumption.minor_food_share
                    if age_years(a.birth_tick, w.current_tick) < tuning.dependency.max_age else 1
                    for a in household_members(w, h) if a.alive
                )
                need[h.household_id] = round(100 * shares * phys.daily_meals_per_member * phys.eat_grain_cost, 6)

            def inventory():
                return [sum(round(getattr(h, f) * 100) for h in homes) for f in fields]

            before = inventory()
            food_days = sum(before) / sum(need.values())
            empty = sum(all(getattr(h, f) <= 0 for f in fields) for h in homes)
            stats["empty_household_days"] += empty
            if empty and food_days >= 12:
                stats["days_empty_despite_12"] += 1
            if w.current_tick in (180, 300, 360, 383, 390, 405, 450, 540, 720):
                snapshots[w.current_tick] = [round(food_days, 2), empty, len(homes)]
            if share:
                stats["transferred_cents"] += redistribute(homes, need, fields)
                if before != inventory():
                    raise ValueError("food balance mismatch")
            if policy is not None:
                policy(w, homes, need)
        original(w)

    agent.step = observe
    try:
        for _ in range(days):
            run_tick(world)
        errors = log.by_type("agent_error") + log.by_type("module_error")
        if errors:
            raise RuntimeError(errors[0])
        deaths = log.by_type("agent_died")
        stats.update(e["payload"]["cause"] for e in deaths)
        stats["born"] = len(log.by_type("agent_born"))
        stats["alive"] = sum(a.alive for a in world.state.human.agents.values())
        stats["forgiven"] = len(log.by_type("debt_forgiven"))
        family = {e["payload"]["agent_name"]: e["tick"] for e in deaths
                  if e["payload"]["household_id"] == "hh_home_wealthy_04"}
        result = dict(seed=seed, days=days, share=share, stats=stats, snapshots=snapshots,
                      deaths_in_wealthy_04=family)
        if policy is not None:
            result["experiment"] = policy.report(world)
        return result
    finally:
        log.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261118)
    parser.add_argument("--days", type=int, default=720)
    parser.add_argument("--share", action="store_true")
    print(json.dumps(simulate(**vars(parser.parse_args())), ensure_ascii=False))
