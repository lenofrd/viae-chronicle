"""Continue an annual snapshot in a fresh database, retaining the complete event prefix."""
import argparse
from contextlib import closing, nullcontext
import gzip
import hashlib
import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

from scripts import evidence
from scripts.checkpoint_trial import restore_world, save_runtime
from scripts.compare_history import reader
from scripts.joint_audit import town, build_world, full_modules, EventLog, run_tick, archive_inputs
from vale.core.state import WorldState


def branch(source, output, start, end, emergency=False, journal=None, split_ratio=None):
    if not 0 < start < end:
        raise ValueError("start and end must be increasing completed days")
    meta = json.loads((source / "inputs.json").read_text(encoding="utf8"))
    seed = meta["seed"]
    data = json.loads((source / f"runtime-{start:05}.json").read_text(encoding="utf8"))
    if data["seed"] != seed or data["next_tick"] != start + 1:
        raise ValueError("wrong checkpoint")
    snapshot = source / f"day-{start:05}.json.gz"
    with gzip.open(snapshot, "rb") as f:
        state = WorldState.model_validate_json(f.read())
    cfg = town(seed)
    cfg.agents.tuning.utility.drive_spread = data.get("drive_spread", 0)
    expected_prefix = evidence.restart_contract(source, start, cfg)
    if split_ratio is not None:
        if emergency or not 0 < split_ratio < 1:
            raise ValueError("choose one intervention with a valid split ratio")
        cfg.agents.tuning.split.asset_ratio = split_ratio
    output.mkdir(parents=True)
    archive_inputs(output, seed, end)
    if meta.get("engine") and (
        evidence.engine(source / "source.zip", normalize_python=True)
        != evidence.engine(output / "source.zip", normalize_python=True)
    ):
        raise ValueError("engine drift: restore frozen source before branching")
    journal = journal or source / "events.db"
    with reader(journal) as original:
        row = original.execute("SELECT max(id) FROM events WHERE tick=?", (start,)).fetchone()
        if row[0] != data["last_id"]:
            raise ValueError("checkpoint and journal disagree")
    destination = output / "events.db"
    log = EventLog(str(destination))
    try:
        world = build_world(cfg, log, modules=full_modules(seed, cfg))
        with closing(sqlite3.connect(destination.resolve().as_uri(), uri=True)) as copy, copy:
            copy.execute("ATTACH DATABASE ? AS old", (journal.resolve().as_uri() + "?mode=ro",))
            copy.execute("INSERT INTO events SELECT * FROM old.events WHERE id<=? ORDER BY id",
                         (data["last_id"],))
        if log.conn.execute("SELECT count(*) FROM events").fetchone()[0] != data["last_id"]:
            raise ValueError("journal has gaps")
        history = evidence.Journal()
        if evidence.prefix(log.conn, start, journal=history) != expected_prefix:
            raise ValueError("checkpoint prefix differs")
        restore_world(world, data, state)
        intervention = nullcontext()
        if emergency:
            from scripts.emergency_trial import DecisionMixin, emergency as prioritize
            intervention = patch.object(DecisionMixin, "_decide", prioritize)
        with intervention:
            while world.current_tick <= end:
                with log.batch():
                    run_tick(world)
        digest = hashlib.sha256()
        count = 0
        for eid, tick, kind, raw in log.conn.execute(
                "SELECT id,tick,event_type,payload FROM events WHERE id>? ORDER BY id", (data["last_id"],)):
            count += 1
            history.add(eid, tick, kind, raw)
            if kind in ("agent_error", "module_error"):
                raise ValueError((eid, tick, kind))
            digest.update(f"{tick}\t{kind}\t{raw}\n".encode())
        if history.day != end:
            raise ValueError("branch ended early")
        with gzip.open(output / f"day-{end:05}.json.gz", "xt", encoding="utf8") as stream:
            stream.write(world.state.model_dump_json())
        save_runtime(world, seed, output / f"runtime-{end:05}.json")
        result = dict(seed=seed, start=start, end=end, emergency=emergency, prefix=data["last_id"],
                      new_events=count, suffix_sha256=digest.hexdigest(),
                      population=sum(a.alive for a in world.state.human.agents.values()))
        result["split_ratio"] = split_ratio
        result["history"] = history.result()
        result["parent"] = dict(prefix=expected_prefix, report=evidence.checksum(source / "report.json"),
                                source=meta["source_sha256"], **evidence.checkpoint(source, start))
        if not emergency and split_ratio is None and end <= meta["days"]:
            with reader(source / "events.db") as original:
                other = hashlib.sha256()
                for tick, kind, raw in original.execute(
                        "SELECT tick,event_type,payload FROM events WHERE id>? AND tick<=? ORDER BY id",
                        (data["last_id"], end)):
                    other.update(f"{tick}\t{kind}\t{raw}\n".encode())
                if digest.digest() != other.digest():
                    raise ValueError(("continuation differs", start, end))
                result["matched"] = True
            expected = source / f"day-{end:05}.json.gz"
            if expected.exists():
                with gzip.open(expected, "rb") as f:
                    if world.state != WorldState.model_validate_json(f.read()):
                        raise ValueError("state mismatch")
                result["state_matched"] = True
        (output / "branch.json").write_text(json.dumps(result, indent=2), encoding="utf8")
        return result
    finally:
        log.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("start", type=int)
    p.add_argument("end", type=int)
    p.add_argument("--emergency", action="store_true")
    p.add_argument("--journal", type=Path)
    p.add_argument("--split-ratio", type=float)
    print(branch(**vars(p.parse_args())))
