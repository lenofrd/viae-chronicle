"""Closed fish stock sensitivity test using the full town's adaptive decisions."""
import argparse
from contextlib import nullcontext
from functools import partial
from pathlib import Path
from unittest.mock import patch

from scripts.joint_audit import run
from vale.domains.wildlife import wildlife


settle = wildlife.settle_pool_harvest


def configure(cfg, args):
    for pool in cfg.resources.values():
        if pool.resource_type == "fish":
            pool.density_growth = not args.baseline
            pool.density_encounter = args.encounter
    cfg.agents.tuning.gathering.actions["fish"].memory_half_life_days = args.memory_days


def limited_catch(world, pool, node_id, requested, *, fraction, release=None, **kwargs):
    if pool.resource_type != "fish" or fraction is None or (release and world.current_tick >= release):
        return settle(world, pool, node_id, requested, **kwargs)
    limit = pool.extraction_limit_per_tick
    used = pool.harvested_this_tick if pool.harvest_tick == world.current_tick else 0
    try:
        pool.extraction_limit_per_tick = min(limit, round((pool.current_stock + used) * fraction, 6))
        return settle(world, pool, node_id, requested, **kwargs)
    finally:
        pool.extraction_limit_per_tick = limit


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, default=20261121)
    parser.add_argument("--days", type=int, default=720)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--fraction", type=float, help="daily ceiling as fraction of opening fish stock")
    parser.add_argument("--release", type=int, help="first day without the extra ceiling")
    parser.add_argument("--uninhabited", action="store_true")
    parser.add_argument("--encounter", action="store_true")
    parser.add_argument("--memory-days", type=float)
    args = parser.parse_args()
    if args.fraction is not None and not 0 <= args.fraction <= 1:
        parser.error("fraction must be in [0,1]")
    if args.release and (args.fraction is None or not 1 < args.release <= args.days):
        parser.error("release requires a quota and a day inside the run")
    if args.memory_days is not None:
        from scripts.experience_trial import experiment
    with (
        patch.object(wildlife, "settle_pool_harvest", partial(limited_catch, fraction=args.fraction,
                                                             release=args.release)),
        experiment(args.output, args.memory_days) if args.memory_days is not None else nullcontext(),
    ):
        run(args.output, args.seed, args.days, uninhabited=args.uninhabited,
            configure=partial(configure, args=args))
