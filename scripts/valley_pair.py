"""Paired uninhabited valley runs. Suppress rain in spring of year two."""
import argparse
from collections import Counter
import json
from pathlib import Path
from time import perf_counter

from scripts.food_experiment import town
from scripts.nature_audit import NatureAudit
from vale.core.calendar import DAYS_PER_YEAR
from vale.core.event_log import EventLog
from vale.core.scheduler import run_tick
from vale.world.assembly import build_world, ecology_modules


def observe(seed, days, dry, *, fixed_brood=False, unlimited_encounters=False, share=None):
    config = town(seed)
    if share is not None:
        if not 0 <= share <= 1:
            raise ValueError("share outside [0,1]")
        config.wildlife_params = config.wildlife_params.model_copy(update={"forage_seed_share": share})
    log = EventLog()
    world = build_world(config, log, modules=ecology_modules(seed, config))
    birds_module = next(m for m in world.modules if m.name == "wildlife_population")
    if fixed_brood:
        birds_module._brood_count = lambda pop, sp: 1
    if unlimited_encounters:
        birds_module._encounter_limit = lambda w, params, pred, link, scope: pred.adults * link.max_prey_per_tick
    seasons = config.natural_params.climate_evolution.seasons
    normal = seasons.copy()
    rows = []
    audit = NatureAudit()
    start = perf_counter()
    try:
        for index in range(days):
            if dry and index == DAYS_PER_YEAR:
                seasons.update({k: v.model_copy(update={"precipitation_prob": 0.0})
                                for k, v in normal.items()})
            if index == DAYS_PER_YEAR + DAYS_PER_YEAR // 4:
                seasons.update(normal)
            day = world.current_tick
            with log.batch():
                run_tick(world)
            local = audit.observe(world, day)
            env = world.state.environment
            plants = [p.biomass for p in env.vegetation_patches.values()]
            birds = list(world.state.wildlife.populations.values())
            area = Counter()
            for patch in env.vegetation_patches.values():
                area[patch.community_type] += patch.area_px
            if world.state.human.agents or not plants or not birds:
                raise ValueError("unexpected population or missing natural state")
            if min(plants) < 0 or any(min(b.adults, b.juveniles) < 0 for b in birds):
                raise ValueError("negative stock")
            if any(sum(b.cohorts.values()) != b.juveniles for b in birds):
                raise ValueError("unbalanced juvenile cohorts")
            rows.append(dict(day=day, local=local, rain=env.climate.precipitation_mm,
                             water=env.water_level_ratio, soil_mm=env.soil_water_mm,
                             sources={k: v.current_stock for k, v in env.water_sources.items()},
                             biomass=sum(plants), area_px=dict(area),
                             adults=sum(b.adults for b in birds),
                             juveniles=sum(b.juveniles for b in birds)))
        errors = log.by_type("module_error")
        if errors:
            raise ValueError(errors[0])
        return dict(seconds=perf_counter()-start, patches=len(plants), rows=rows, audit=audit.report(),
                    fixed_brood=fixed_brood, unlimited_encounters=unlimited_encounters,
                    events=log.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0])
    finally:
        seasons.update(normal)
        log.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, default=20261121)
    parser.add_argument("--days", type=int, default=3*DAYS_PER_YEAR)
    parser.add_argument("--fixed-brood", action="store_true")
    parser.add_argument("--unlimited-encounters", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    runs = {}
    failed = []
    for name in ("normal", "dry"):
        run = observe(args.seed, args.days, name == "dry", fixed_brood=args.fixed_brood,
                      unlimited_encounters=args.unlimited_encounters)
        runs[name] = run["rows"]
        (args.output / (name+".json")).write_text(json.dumps(dict(seed=args.seed, **run)))
        if run["audit"]["errors"]:
            failed.append((name, len(run["audit"]["errors"]), run["audit"]["errors"][0]))
        print(name, run["seconds"], run["events"], run["rows"][-1])
    if runs["normal"][:DAYS_PER_YEAR] != runs["dry"][:DAYS_PER_YEAR]:
        raise ValueError("pre-treatment drift")
    if failed:
        raise ValueError(failed)
