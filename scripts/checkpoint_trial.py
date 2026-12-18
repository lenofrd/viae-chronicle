"""Restore the first annual world snapshot and verify the continuation in a fresh process."""
import argparse
import gzip
import json
from pathlib import Path
from random import Random

from scripts.joint_audit import town, build_world, full_modules, EventLog, run_tick
from scripts.compare_history import reader, compare
from scripts import evidence
from vale.core.state import WorldState

FIELDS = {
    "climate": ["rng", "_mean_slope"],
    "vegetation": ["_bootstrapped", "_soil_factor", "_sustained", "_relief", "_pressure", "_forest_anchor"],
    "wildlife_population": ["_bootstrapped", "_last_season", "_starvation", "_next_breeding",
                            "_death_acc", "_death_acc_juv", "_encounters"],
    "agents": ["rng"],
    "xigu_events": ["_rituals_seen", "_landslide_years"],
}


def encode(value):
    if isinstance(value, Random):
        return value.getstate()
    if isinstance(value, set):
        return sorted(value)
    if isinstance(value, dict):
        return list(value.items())
    return value


def restore(module, key, value):
    if key == "rng":
        version, vector, gaussian = value
        module.rng.setstate((version, tuple(vector), gaussian))
    elif key == "_encounters":
        module._encounters = {tuple(pair): v for pair, v in value}
    elif key == "_rituals_seen":
        module._rituals_seen = set(map(tuple, value))
    elif key == "_landslide_years":
        module._landslide_years = set(value)
    elif isinstance(getattr(module, key), dict):
        setattr(module, key, dict(value))
    else:
        setattr(module, key, value)


def restore_world(world, data, state):
    expected = {m.name: set(FIELDS[m.name]) for m in world.modules if m.name in FIELDS}
    if {name: set(fields) for name, fields in data["modules"].items()} != expected:
        raise ValueError("incompatible runtime fields")
    world.state = state
    for module in world.modules:
        for key in FIELDS.get(module.name, ()):
            restore(module, key, data["modules"][module.name][key])
    world.current_tick = data["next_tick"]


def save_runtime(world, seed, target):
    day = world.current_tick - 1
    modules = {m.name: {key: encode(getattr(m, key)) for key in FIELDS[m.name]}
               for m in world.modules if m.name in FIELDS}
    last_id = world.event_log.conn.execute("SELECT max(id) FROM events").fetchone()[0]
    with target.open("x", encoding="utf8") as stream:
        json.dump(dict(seed=seed, drive_spread=world.config.agents.tuning.utility.drive_spread,
                       next_tick=world.current_tick, snapshot=f"day-{day:05}.json.gz",
                       last_id=last_id, modules=modules), stream)


def run(path, source, resume, end):
    seed = json.loads((source / "inputs.json").read_text())["seed"]
    cfg = town(seed)
    cfg.agents.tuning.utility.drive_spread = evidence.load(source / "runtime-00001.json").get("drive_spread", 0)
    if path.resolve() == source.resolve():
        raise ValueError("source cannot be restart destination")
    if not resume:
        path.mkdir(parents=True)
    db = path / "events.db"
    if resume and not db.is_file():
        raise FileNotFoundError(db)
    runtime = path / "runtime.json"
    if resume:
        data = evidence.load(runtime)
        day = data["next_tick"] - 1
        if data != evidence.load(source / f"runtime-{day:05}.json"):
            raise ValueError("restart runtime differs from original")
        witness = evidence.restart_contract(source, day, cfg)
        with reader(db) as stored:
            if (evidence.prefix(stored, day) != witness
                    or stored.execute("SELECT max(id) FROM events").fetchone()[0] != data["last_id"]):
                raise ValueError("checkpoint and journal differ")
    log = EventLog(str(db))
    try:
        world = build_world(cfg, log, modules=full_modules(seed, cfg))
        if resume:
            with gzip.open(source / f"day-{day:05}.json.gz", "rb") as f:
                restore_world(world, data, WorldState.model_validate_json(f.read()))
        if end < world.current_tick:
            raise ValueError("end precedes restart")
        while world.current_tick <= end:
            with log.batch():
                run_tick(world)
        snapshot = f"day-{end:05}.json.gz"
        with gzip.open(source / snapshot, "rb") as f:
            expected = WorldState.model_validate_json(f.read())
        with reader(source / "events.db") as reference:
            result = compare(log.conn, reference)
        if world.state != expected or result["through"] != end:
            raise ValueError(("snapshot mismatch", end))
        if not resume:
            save_runtime(world, seed, runtime)
        print(json.dumps(result))
    finally:
        log.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    p.add_argument("path", type=Path)
    p.add_argument("end", type=int)
    p.add_argument("--resume", action="store_true")
    a = p.parse_args()
    run(a.path, a.source, a.resume, a.end)
