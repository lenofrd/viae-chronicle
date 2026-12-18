"""Diagnose clustered deaths and test one mechanism per isolated world."""
from collections import Counter, defaultdict
import gzip
import json


def save_trace(path, run):
    data = json.dumps(run, ensure_ascii=False).encode()
    path.write_bytes(gzip.compress(data, compresslevel=1, mtime=0))


def read_trace(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def unreachable_checks(run):
    """Find blocked recovery even in a run with no deaths or proposed intervention."""
    for day, key, stage, before, ceiling, hunger, limit, stamina, cap, gate, after in run["checks"]:
        if before < ceiling and hunger < limit and stamina <= cap <= gate and after == before:
            yield day, key, stage, stamina, cap, gate


def recovery_alerts(run):
    groups = defaultdict(dict)
    for day, key, stage, _, cap, gate in unreachable_checks(run):
        people = groups[stage, cap, gate]
        people[key] = min(day, people.get(key, day))
    return [dict(stage=stage, cap=cap, gate=gate, first_day=min(people.values()),
                 people=len(people))
            for (stage, cap, gate), people in groups.items()]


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
    for day, key, stage, stamina, cap, gate in unreachable_checks(run):
        if stamina > cap * gate / 100:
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


def compare(base, trial, *, clusters=None):
    targets = candidates(scan(base) if clusters is None else clusters)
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
    unexplained = {}
    for cluster in clusters:
        labels = Counter(v["cause"] for v in cluster["members"].values() if not v.get("cold_chain"))
        if labels:
            unexplained[cluster["day"]] = dict(labels)
    return dict(scenario=base["scenario"], seed=base["seed"], days=base["days"],
                unreachable_recovery=recovery_alerts(base),
                deaths=sum(kind == "agent_died" for _, kind, _ in base["events"]),
                clusters={c["day"]: len(c["members"]) for c in clusters},
                unexplained_in_clusters=unexplained,
                cold_chain_days=[c["day"] for c in clusters
                                 if any(v.get("cold_chain") for v in c["members"].values())],
                cold_chain_people=len(chain),
                cold_chain_gained_and_no_death=sum(outcomes[k]["gained_and_no_death"] for k in chain)
                if outcomes else None,
                candidates=len(candidates(clusters)),
                gained_and_no_death=sum(x["gained_and_no_death"] for x in outcomes.values())
                if outcomes else None)


def report(base, trial=None, *, clusters=None):
    if clusters is None:
        clusters = scan(base)
    outcomes = compare(base, trial, clusters=clusters) if trial is not None else {}
    runs = [base] if trial is None else [base, trial]
    measurements = [{k: r[k] for k in ("digest", "seconds", "event_count", "stream_bytes", "stats")}
                    for r in runs]
    return dict(summary=brief(base, clusters, outcomes), clusters=clusters, outcomes=outcomes,
                runs=measurements)


def diagnose(base, clusters, window=30):
    """Follow the last active days before incapacity, without filtering by cause."""
    actions = defaultdict(list)
    households = defaultdict(list)
    for row in base["actions"]:
        actions[row[1]].append(row)
        households[row[2]].append(row)
    cases = {}
    for cluster in clusters:
        for key, member in cluster["members"].items():
            end = member["incapacitated"] or cluster["day"]
            rows = [r for r in actions[key] if end - window <= r[0] < end]
            if not rows:
                continue
            home = rows[-1][2]
            family = [r for r in households[home] if end - window <= r[0] < end]
            danger = [r for r in rows if r[4] > base["hunger_limit"]]
            empty = sorted({r[0] for r in danger if r[6] == 0})
            gains = Counter()
            for r in family:
                if r[7] > r[6]:
                    gains[r[3]] += round((r[7] - r[6]) * 100)
            cases[key] = dict(food_gains={a: n / 100 for a, n in gains.items()}, home=home, end=end, death=cluster["day"],
                              actions=Counter(r[3] for r in rows),
                              household_actions=Counter(r[3] for r in family),
                              members_seen=len({r[1] for r in family}),
                              empty_days=empty,
                              dry_days=sorted({r[0] for r in danger if r[8] < base["meal_water"]}),
                              food_borrowed=(gains["borrow_food"] + gains["borrow_grain"]) / 100,
                              last_action=rows[-1])
    exposed = {k: v for k, v in cases.items() if v["empty_days"]}
    days = sorted({d for v in exposed.values() for d in v["empty_days"]})
    plans = {}
    if days:
        plans["supply"] = dict(mode="supply", start=days[0],
                               homes=sorted({v["home"] for v in exposed.values()}))
        if any(base["supply"][str(d)][3] for d in days):
            plans["share"] = dict(mode="share", start=days[0])
    late = {}
    for key, case in exposed.items():
        last = case["last_action"]
        if (last[0] == case["end"] - 1 and last[3] == "rest"
                and last[5] > base["hunger_limit"] and last[7] > 0 and last[9] >= base["meal_water"]
                and any(r[0] == last[0] and r[3] in ("borrow_food", "borrow_grain")
                        and r[7] > r[6] for r in actions[key])):
            late[key] = last[0]
    if late:
        plans["travel"] = dict(mode="travel", start=min(late.values()), dates=late)
    return dict(cases=cases, plans=plans, cohort=sorted(exposed), window=window)


def evaluate(base, trial, diagnosis, mode):
    plan = diagnosis["plans"][mode]
    start = plan["start"]
    if (trial.get("relief") != plan or trial["targets"] or base["targets"] or base.get("relief")
            or any(base[k] != trial[k] for k in ("seed", "scenario", "days"))):
        raise ValueError("unmatched resource trial")
    if (base["prefixes"][str(start)] != trial["prefixes"][str(start)]
            or base["supply"][str(start)] != trial["supply"][str(start)]):
        raise ValueError("pre-intervention drift")
    changed = bool(trial.get("discounts") if mode == "travel" else trial["transfers"])
    if not changed and base["digest"] != trial["digest"]:
        raise ValueError("world changed without intervention")
    cohort = sorted(plan.get("dates", diagnosis["cohort"]))
    deaths = {p["agent_id"]: d for d, k, p in trial["events"] if k == "agent_died"}
    active = {r[1] for r in trial["actions"] if r[0] == trial["days"]}
    results = {}
    for key in cohort:
        case = diagnosis["cases"][key]
        since = max(start, case["end"] - diagnosis["window"])
        rows = [r for r in trial["actions"] if r[1] == key and since <= r[0] < case["end"]]
        if mode == "travel":
            rows = [r for r in rows if r[0] == plan["dates"][key]]
            loan = next((i for i, r in enumerate(rows)
                         if r[3] in ("borrow_food", "borrow_grain") and r[7] > r[6]), len(rows))
            rows = rows[loan + 1:]
        results[key] = dict(death=deaths.get(key), baseline_death=case["death"],
                            active_at_end=key in active and key not in deaths,
                            meals=sum(r[3] == "eat" for r in rows),
                            hungry_empty_days=len({r[0] for r in rows
                                                   if r[4] > base["hunger_limit"] and not r[6]}))
    if mode == "travel":
        response = sum(v["meals"] > 0 and k in trial["discounts"] for k, v in results.items())
        measure = "ate_after_loan"
    else:
        response = sum(v["hungry_empty_days"] < len(diagnosis["cases"][k]["empty_days"])
                       and v["meals"] > 0 and (v["death"] or trial["days"] + 1) >= diagnosis["cases"][k]["death"]
                       for k, v in results.items())
        measure = "fewer_empty_days_with_meal_and_no_earlier_death"
    return dict(applied=changed, cohort=len(cohort), outcomes=results,
                measure=measure, responded=response if changed else None,
                active_at_end=sum(v["active_at_end"] for v in results.values()),
                village_alive_delta=trial["stats"]["alive"] - base["stats"]["alive"],
                amount=sum(n for _, n in trial["transfers"]) / 100,
                meal_costs=trial.get("discounts", {}), digest=trial["digest"])


def investigate(base, result, directory, run=None):
    """Generate plans from the baseline only. Offline replay never launches a trial."""
    if "actions" not in base:
        return
    diagnosis = diagnose(base, result["clusters"])
    result["diagnosis"] = diagnosis
    summary = result["summary"]
    summary["meals_without_food_loss"] = len(base["free_meals"])
    diagnosis["accounting_examples"] = base["free_meals"][:3]
    summary["hungry_with_empty_stock"] = len(diagnosis["cohort"])
    cohort = [diagnosis["cases"][key] for key in diagnosis["cohort"]]
    summary["households_exposed"] = len({c["home"] for c in cohort})
    summary["exposed_with_family_borrowing"] = sum(c["food_borrowed"] > 0 for c in cohort)
    summary["exposed_with_low_water"] = sum(bool(c["dry_days"]) for c in cohort)
    summary["proposed"] = list(diagnosis["plans"])
    diagnosis["findings"] = {
        "accounting_anomaly": bool(base["free_meals"]),
        "cluster_members_without_resource_or_cold_evidence": sorted(
            key for c in result["clusters"] for key, evidence in c["members"].items()
            if not evidence.get("cold_chain") and key not in diagnosis["cohort"]
        ),
    }
    diagnosis["trials"] = {}
    for mode, plan in diagnosis["plans"].items():
        path = directory / f"{mode}.json.gz"
        if run is not None:
            trial = run(base["seed"], base["days"], base["scenario"], relief=plan)
            save_trace(path, trial)
        elif path.is_file():
            trial = read_trace(path)
        else:
            continue
        metrics = evaluate(base, trial, diagnosis, mode)
        diagnosis["trials"][mode] = metrics
        if not metrics["applied"]:
            verdict = "not_tested"
        elif not metrics["responded"]:
            verdict = "no_observed_response"
        elif metrics["responded"] == metrics["cohort"]:
            verdict = "response_in_all"
        else:
            verdict = "partial_response"
        diagnosis["findings"][mode] = verdict
        summary.setdefault("trials", {})[mode] = {
            k: metrics[k] for k in ("applied", "cohort", "measure", "responded", "active_at_end", "village_alive_delta")
        }


def attach_audit(result, ledger, base):
    from scripts.resource_audit import reconcile
    if ledger["digest"] != base["digest"]:
        raise ValueError("ledger and event stream differ")
    audit = reconcile(ledger)
    if audit["days"] != base["days"]:
        raise ValueError("incomplete ledger")
    result["audit"] = audit
    result["summary"]["audit"] = dict(
        days=audit["days"], meals=audit["meals"]["count"],
        food_shortfall=(audit["meals"]["due"] - audit["meals"]["taken"]) / 100,
        flags={k: len(v) for k, v in audit["issues"].items()})


def analyze(base, directory, *, trial=None, ledger=None, run=None, clusters=None):
    result = report(base, trial, clusters=clusters)
    investigate(base, result, directory, run)
    if ledger is not None:
        attach_audit(result, ledger, base)
    return result


def replay(directory, *, reference=None):
    base = read_trace(directory / "base.json.gz")
    trial = directory / "trial.json.gz"
    ledger = directory / "ledger.json.gz"
    result = analyze(base, directory,
                     trial=read_trace(trial) if trial.exists() else None,
                     ledger=read_trace(ledger) if ledger.exists() or base.get("audited") else None)
    if reference is not None:
        if directory.samefile(reference):
            raise ValueError("comparison requires two distinct runs")
        previous = read_trace(reference / "base.json.gz")
        for key in ("scenario", "seed", "days", "digest", "checks", "stats"):
            if base[key] != previous[key]:
                raise ValueError(f"baseline mismatch: {key}")
        original = replay(reference)
        for report_data in (original, result):
            for measurement in report_data["runs"]:
                measurement.pop("seconds", None)
        if result != original:
            raise ValueError("diagnosis, trial or resource audit mismatch")
        result["summary"]["verified_against"] = str(reference)
    return result


def main():
    import argparse
    import hashlib
    from pathlib import Path
    import platform
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", help="Experiment name (see scripts/RESEARCH.md)")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--days", type=int)
    parser.add_argument("--repeat", action="store_true")
    experiments = parser.add_mutually_exclusive_group()
    experiments.add_argument("--audit-resources", dest="experiment", action="store_const", const="audit-resources",
                             help="Reconcile household stocks and flows without intervention")
    experiments.add_argument("--investigate", dest="experiment", action="store_const", const="investigate",
                             help="Test resource hypotheses separately instead of recovery")
    experiments.add_argument("--baseline-only", dest="experiment", action="store_const", const="baseline-only", help="Diagnose without intervention")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--details", action="store_true", help="Print original scenario metrics only")
    mode.add_argument("--output", type=Path, help="New evidence directory")
    mode.add_argument("--read", type=Path, help="Rescan compressed evidence without the simulator")
    mode.add_argument("--list", action="store_true", help="List saved default runs as JSON")
    parser.add_argument("--against", type=Path, help="Compare --read with an earlier run")
    args = parser.parse_args()
    root = Path(".check/research")
    if args.against and not args.read:
        parser.error("--against requires --read")
    if args.read or args.list:
        if args.repeat or args.experiment or any(x is not None for x in (args.days, args.seed, args.scenario)):
            parser.error("run options cannot change a recorded experiment")
        if args.list:
            print(json.dumps([dict(path=str(p.parent), complete=(p.parent / "report.json").is_file())
                              for p in sorted(root.glob("*/base.json.gz"))]))
        else:
            print(json.dumps(replay(args.read, reference=args.against)["summary"]))
        return

    from scripts.research_trace import SCENARIOS, collect
    if args.scenario is not None and args.scenario not in SCENARIOS:
        parser.error("choose a scenario from " + ", ".join(SCENARIOS))
    from vale.core.calendar import DAYS_PER_YEAR
    from vale.world.assembly import DEFAULT_SEED
    if args.days is None:
        args.days = 2 * DAYS_PER_YEAR
    if args.days < 1:
        parser.error("days must be positive")
    params = DEFAULT_SEED if args.seed is None else args.seed, args.days, args.scenario or "standard"
    if args.details:
        if args.repeat or args.experiment:
            parser.error("--details only supports scenario, days and seed")
        from scripts.research_trace import details
        print(json.dumps(details(*params)))
        return
    if args.output is None:
        from tempfile import mkdtemp
        root.mkdir(parents=True, exist_ok=True)
        args.output = Path(mkdtemp(dir=root, prefix=f"{args.scenario or 'standard'}-"))
    else:
        args.output.mkdir(parents=True, exist_ok=False)
    import sys
    print(f"Evidence: {args.output}", file=sys.stderr)

    digest = hashlib.sha256()
    for root in ("src/vale", "scripts", "config"):
        for path in sorted(Path(root).rglob("*")):
            if path.suffix in (".py", ".yaml", ".yml", ".json"):
                digest.update(path.as_posix().encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    meta = dict(source=digest.hexdigest(), python=platform.python_version(), repeat=False,
                baseline_only=args.experiment == "baseline-only", investigate=args.experiment == "investigate")
    ledger = None
    if args.experiment == "audit-resources":
        from scripts.resource_audit import Audit
        audit = Audit()
        base = collect(*params, audit=audit)
        base["audited"] = True
        ledger = dict(vars(audit), digest=base["digest"])
        save_trace(args.output / "ledger.json.gz", ledger)
    else:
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
    if targets and not args.experiment:
        trial = collect(*params, targets)
        save_trace(args.output / "trial.json.gz", trial)
    result = analyze(base, args.output, trial=trial, ledger=ledger, clusters=clusters,
                     run=collect if args.experiment == "investigate" else None)
    result["meta"] = meta
    # A report marks a complete run. Interrupted runs retain their raw evidence.
    pending = args.output / "report.tmp"
    pending.write_text(json.dumps(result, ensure_ascii=False), encoding="utf8")
    pending.replace(args.output / "report.json")
    print(json.dumps(result["summary"]))


if __name__ == "__main__":
    main()
