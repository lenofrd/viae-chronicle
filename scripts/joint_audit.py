"""Audit generated full-module worlds and retain their complete event stream."""
import argparse
import gzip
import hashlib
import json
import platform
import sys
from zipfile import ZipFile, ZIP_DEFLATED
from pathlib import Path
from time import perf_counter

from scripts import evidence
from scripts.food_experiment import town
from vale.world.xigu import validate_gathering
from scripts.nature_audit import NatureAudit
from scripts.pool_audit import reconcile_pools
from scripts.resource_audit import Audit, reconcile
from vale.core.event_log import EventLog
from vale.core.scheduler import run_tick
from vale.core.calendar import DAYS_PER_YEAR
from vale.world.assembly import build_world, ecology_modules, full_modules


def attach_evening_trial(agents, after_agents):
    # AgentModule.step clears travel and spare time in its finally block.
    step = agents._step_day

    def trial(w):
        step(w)
        after_agents(w, agents)

    agents._step_day = trial


def archive_inputs(output, seed, days):
    with ZipFile(output / "source.zip", "x", compression=ZIP_DEFLATED) as archive:
        for root in ("src/vale", "scripts", "config"):
            for path in sorted(Path(root).rglob("*")):
                if path.suffix in (".py", ".yaml", ".yml", ".json"):
                    archive.writestr(path.as_posix(), path.read_bytes())
    meta = dict(seed=seed, days=days, python=platform.python_version(), system=platform.platform(),
                command=sys.orig_argv, source_sha256=hashlib.sha256((output / "source.zip").read_bytes()).hexdigest())
    (output / "inputs.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf8")


def run(output, seed, days, *, after_agents=None, uninhabited=False, configure=None, snapshots=False,
        drive_spread=None):
    if days < 1:
        raise ValueError('days must be positive')
    output.mkdir(parents=True)
    archive_inputs(output, seed, days)
    start = perf_counter()
    cfg = town(seed)
    if drive_spread is not None:
        if not 0 <= drive_spread <= 1:
            raise ValueError("invalid drive spread")
        cfg.agents.tuning.utility.drive_spread = drive_spread
    if configure:
        configure(cfg)
    validate_gathering(cfg.agents.tuning.gathering.actions, cfg.resources)
    inputs = evidence.load(output / "inputs.json")
    inputs.update(format=1, configuration=evidence.configuration(cfg),
                  engine=evidence.engine(output / "source.zip"), uninhabited=uninhabited,
                  custom_step=after_agents is not None)
    (output / "inputs.json").write_text(json.dumps(inputs, ensure_ascii=False), encoding="utf8")
    db = output / "events.db"
    log = EventLog(str(db))
    try:
        assemble = ecology_modules if uninhabited else full_modules
        world = build_world(cfg, log, modules=assemble(seed, cfg))
        if after_agents:
            agents = next(m for m in world.modules if m.name == "agents")
            attach_evening_trial(agents, after_agents)
        human = Audit()
        nature = NatureAudit()
        human.snapshot(world, world.current_tick - 1)
        daily = []
        snapshot_errors = []
        saved_days = set()
        for _ in range(days):
            day = world.current_tick
            with log.batch():
                run_tick(world)
            human.snapshot(world, day)
            if uninhabited and (world.state.human.agents or world.state.human.households):
                raise ValueError("residents in uninhabited trial")
            birds = nature.observe(world, day)
            env = world.state.environment
            daily.append(dict(day=day, birds=birds, soil=env.soil_water_mm,
                              groundwater=env.water_level_ratio,
                              vegetation=sum(p.biomass for p in env.vegetation_patches.values()),
                              population=sum(a.alive for a in world.state.human.agents.values()),
                              seconds=perf_counter()-start, bytes=db.stat().st_size))
            if snapshots and (day % DAYS_PER_YEAR == 0 or day == days or day == 1):
                from scripts.checkpoint_trial import save_runtime
                saved_days.add(day)
                save_runtime(world, seed, output / f"runtime-{day:05}.json")
                raw = world.state.model_dump_json()
                with gzip.open(output / f"day-{day:05}.json.gz", "xt", encoding="utf8") as stream:
                    stream.write(raw)
                if type(world.state).model_validate_json(raw) != world.state:
                    snapshot_errors.append(day)
                with (output / "checkpoints.jsonl").open("a", encoding="utf8") as stream:
                    stream.write(json.dumps(daily[-1]) + "\n")
        journal = evidence.Journal()
        checkpoints = {}
        for eid, tick, kind, raw in log.conn.execute("SELECT id,tick,event_type,payload FROM events ORDER BY id"):
            if tick != journal.day and journal.day in saved_days:
                checkpoints[str(journal.day)] = journal.result() | evidence.checkpoint(output, journal.day)
            journal.add(eid, tick, kind, raw)
            human.record(tick, kind, raw, json.loads(raw) if kind == "agent_action_taken" else None)
        if journal.day != days:
            raise ValueError("incomplete event stream")
        if snapshots:
            checkpoints[str(days)] = journal.result() | evidence.checkpoint(output, days)
        with gzip.open(output / "ledger.json.gz", "wt", encoding="utf8") as stream:
            json.dump(vars(human), stream, ensure_ascii=False)
        pools = reconcile_pools(log.conn)
        actual = {node: round(pool.current_stock * 1e6)
                  for domain in (world.state.environment.ecological_resources, world.state.wildlife.pools)
                  for node, pool in domain.items()}
        if pools["closing"] != actual:
            pools["errors"].append(["runtime", actual])
        report = dict(seed=seed, days=days, events=journal.count, digest=journal.result()["digest"], pools=pools,
                      configuration=inputs["configuration"], checkpoints=checkpoints,
                      daily=daily, nature=nature.report(), human=reconcile(vars(human)),
                      modules=[m.name for m in world.modules],
                      errors=log.by_type("agent_error") + log.by_type("module_error"))
    finally:
        log.close()
    report.update(seconds=perf_counter()-start, bytes=db.stat().st_size, snapshot_errors=snapshot_errors)
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf8")
    if any((snapshot_errors, report["errors"], report["nature"]["errors"], report["human"]["issues"],
            report["human"]["untyped_reconciliation"], pools["errors"])):
        raise ValueError(f"Unreconciled run in {output}")
    with (output / "complete.json").open("x", encoding="utf8") as receipt:
        json.dump(evidence.receipt(output), receipt)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, default=20261121)
    parser.add_argument("--days", type=int, default=720)
    parser.add_argument("--snapshots", action="store_true")
    parser.add_argument("--drive-spread", type=float, help="relative variation of individual production motivation")
    parser.add_argument("--memory-days", type=float, help="Trace decisions with the configured fishing half-life")
    args = parser.parse_args()
    if args.memory_days is None:
        run(args.output, args.seed, args.days, snapshots=args.snapshots, drive_spread=args.drive_spread)
    else:
        from scripts.experience_trial import experiment

        def verify_memory(cfg):
            if cfg.agents.tuning.gathering.actions["fish"].memory_half_life_days != args.memory_days:
                raise ValueError("observer must match the configured memory")

        with experiment(args.output, args.memory_days):
            run(args.output, args.seed, args.days, snapshots=args.snapshots, configure=verify_memory,
                drive_spread=args.drive_spread)
