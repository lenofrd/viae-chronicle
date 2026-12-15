"""Scan every death day. Only nominate a recovery intervention with direct evidence."""
from collections import defaultdict
import gzip
import json


def save_trace(path, run):
    data = json.dumps(run, ensure_ascii=False).encode()
    path.write_bytes(gzip.compress(data, compresslevel=1, mtime=0))


def read_trace(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def scan(run, min_deaths=2):
    deaths = defaultdict(list)
    cold = defaultdict(list)
    incapacitated = {}
    healed = defaultdict(int)
    for day, kind, p in run["events"]:
        key = p["agent_id"]
        if kind == "agent_died":
            deaths[day].append((key, p["cause"]))
        elif kind == "cold_exposure":
            if p["loss"] > 0:
                cold[key].append((day, p))
        elif kind == "agent_incapacitated":
            incapacitated[key] = day
        elif kind == "health_recovered":
            healed[key] += 1

    blocked = defaultdict(list)
    for day, key, stage, before, ceiling, hunger, limit, stamina, cap, gate, after in run["checks"]:
        if (before < ceiling and hunger < limit and stamina <= cap <= gate
                and stamina > cap * gate / 100 and after == before):
            blocked[key].append((day, stage, cap, gate))

    clusters = []
    for day, entries in sorted(deaths.items()):
        if len(entries) < min_deaths:
            continue
        members = {}
        for key, cause in entries:
            exposures = cold[key]
            losses = [p["loss"] for _, p in exposures]
            rows = blocked[key]
            evidence = dict(cause=cause, cold_days=len(losses), cold_loss=round(sum(losses), 3),
                            incapacitated=incapacitated.get(key), recoveries=healed[key])
            if rows:
                first, stage, cap, gate = rows[0]
                evidence.update(first=first, stage=stage, cap=cap, gate=gate, opportunities=len(rows))
                # Only a continuous damage ledger ending at incapacity supports this mechanism.
                evidence["cold_chain"] = bool(
                    exposures and not healed[key] and exposures[-1][0] == incapacitated.get(key)
                    and exposures[-1][1]["health_after"] == 0
                    and all(a["health_after"] == b["health_before"]
                            for (_, a), (_, b) in zip(exposures, exposures[1:]))
                    and abs(sum(losses) - exposures[0][1]["health_before"]) < 1e-6
                )
            members[key] = evidence
        clusters.append(dict(day=day, members=members))
    return clusters


def candidates(clusters):
    return sorted(k for c in clusters for k, v in c["members"].items() if "opportunities" in v)


def compare(base, trial):
    targets = candidates(scan(base))
    if not targets or targets != trial["targets"] or base["targets"]:
        raise ValueError("unmatched intervention")
    if any(base[k] != trial[k] for k in ("seed", "days", "scenario")):
        raise ValueError("unmatched worlds")
    if not trial.get("changes"):
        raise ValueError("no intervention applied")
    # Before the first gate changes, every observed input should be identical.
    first = next((i for i, row in enumerate(base["checks"])
                  if row[1] in targets and row[8] <= row[9]), None)
    if (first is None or trial["checks"][:first] != base["checks"][:first]
            or len(trial["checks"]) <= first
            or trial["checks"][first][:9] != base["checks"][first][:9]
            or trial["checks"][first][9] != base["checks"][first][8] * base["checks"][first][9] / 100):
        raise ValueError("pre-intervention drift or unexpected gate")
    deaths = {p["agent_id"]: d for d, kind, p in trial["events"] if kind == "agent_died"}
    gains = defaultdict(list)
    for day, key, _, before, _, _, _, stamina, cap, gate, after in trial["checks"]:
        if key in targets and after > before and gate < stamina <= cap:
            gains[key].append(day)
    return {k: dict(first_gain=min(gains[k], default=None), death=deaths.get(k),
                    gained_and_no_death=bool(gains[k]) and k not in deaths) for k in targets}


def brief(base, clusters, outcomes):
    chain = [k for c in clusters for k, v in c["members"].items() if v.get("cold_chain")]
    return dict(scenario=base["scenario"], seed=base["seed"], days=base["days"],
                deaths=sum(kind == "agent_died" for _, kind, _ in base["events"]),
                clusters={c["day"]: len(c["members"]) for c in clusters},
                cold_chain_days=[c["day"] for c in clusters
                                 if any(v.get("cold_chain") for v in c["members"].values())],
                cold_chain_people=len(chain),
                cold_chain_gained_and_no_death=sum(outcomes[k]["gained_and_no_death"] for k in chain)
                if outcomes else None,
                candidates=len(candidates(clusters)),
                gained_and_no_death=sum(x["gained_and_no_death"] for x in outcomes.values())
                if outcomes else None)


def report(base, trial=None):
    clusters = scan(base)
    outcomes = compare(base, trial) if trial is not None else {}
    runs = [base] if trial is None else [base, trial]
    measurements = [{k: r[k] for k in ("digest", "seconds", "event_count", "stream_bytes", "stats")}
                    for r in runs]
    return dict(summary=brief(base, clusters, outcomes), clusters=clusters, outcomes=outcomes,
                runs=measurements)


def main():
    import argparse
    import hashlib
    from pathlib import Path
    import platform
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=["standard", "plan"])
    parser.add_argument("--seed", type=int)
    parser.add_argument("--days", type=int)
    parser.add_argument("--repeat", action="store_true")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path, help="New evidence directory")
    mode.add_argument("--read", type=Path, help="Rescan compressed evidence without the simulator")
    args = parser.parse_args()
    if args.read:
        if args.repeat or any(x is not None for x in (args.days, args.seed, args.scenario)):
            parser.error("run options cannot change a recorded experiment")
        base = read_trace(args.read / "base.json.gz")
        path = args.read / "trial.json.gz"
        trial = read_trace(path) if path.exists() else None
        print(json.dumps(report(base, trial)["summary"]))
        return

    from scripts.research_trace import collect
    from vale.core.calendar import DAYS_PER_YEAR
    from vale.world.assembly import DEFAULT_SEED
    if args.days is None:
        args.days = 2 * DAYS_PER_YEAR
    if args.days < 1:
        parser.error("days must be positive")
    args.output.mkdir(parents=True, exist_ok=False)

    digest = hashlib.sha256()
    for root in ("src/vale", "scripts", "config"):
        for path in sorted(Path(root).rglob("*")):
            if path.suffix in (".py", ".yaml", ".yml", ".json"):
                digest.update(path.as_posix().encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    meta = dict(source=digest.hexdigest(), python=platform.python_version(), repeat=False)
    params = DEFAULT_SEED if args.seed is None else args.seed, args.days, args.scenario or "standard"
    base = collect(*params)
    save_trace(args.output / "base.json.gz", base)
    clusters = scan(base)
    if args.repeat:
        repeat = collect(*params)
        if base["digest"] != repeat["digest"] or base["checks"] != repeat["checks"]:
            raise RuntimeError("replay diverged")
        meta.update(repeat=True, repeat_seconds=repeat["seconds"])
    targets = candidates(clusters)
    trial = None
    if targets:
        trial = collect(*params, targets)
        save_trace(args.output / "trial.json.gz", trial)
    result = dict(meta=meta, **report(base, trial))
    (args.output / "report.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf8")
    print(json.dumps(result["summary"]))


if __name__ == "__main__":
    main()
