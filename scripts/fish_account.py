"""Validate density-dependent fish trials independently against recorded weather and catches."""
import json
from collections import Counter
from pathlib import Path
import sys

from scripts.compare_history import reader
from scripts.fish_pressure import outcomes


def verify(directory):
    meta = json.loads((directory / "inputs.json").read_text(encoding="utf8"))
    argv = meta["command"]
    if "scripts.fish_trial" not in argv:
        raise ValueError("expected fish_trial input manifest")
    fraction = float(argv[argv.index("--fraction")+1]) if "--fraction" in argv else None
    density = "--baseline" not in argv
    release = int(argv[argv.index("--release")+1]) if "--release" in argv else None
    rows, errors = [], []
    with reader(directory / "events.db") as db:
        stats = outcomes(db)
        sql = """SELECT id,tick,event_type,payload FROM events WHERE event_type IN (
            'resource_pool_initialized','resource_regenerated','resource_harvested',
            'resource_harvest_refused','weather_changed','agent_died','agent_born') ORDER BY id"""
        pool = None
        for eid, tick, kind, raw in db.execute(sql):
            p = json.loads(raw)
            if kind == "weather_changed":
                row = dict(day=tick, season=p["season"], added=0, removed=0, events=[], deaths=[], births=[])
                rows.append(row)
            elif kind in ("agent_died", "agent_born"):
                row["deaths" if kind == "agent_died" else "births"].append([eid, p["agent_id"]])
            elif p["resource_node"] == "river_town":
                if kind == "resource_pool_initialized":
                    pool = p["pool"]
                elif kind == "resource_regenerated":
                    row["added"] += p["amount"]
                    row["regeneration_id"] = eid
                else:
                    row["removed"] += p["granted"] if kind == "resource_harvest_refused" else p["amount"]
                    row["events"].append([eid, p["agent_id"], p["household_id"], p.get("amount", 0)])
        actions = Counter()
        labour = Counter()
        for day, raw in db.execute("SELECT tick,payload FROM events WHERE event_type='agent_action_taken'"):
            p = json.loads(raw)
            row = rows[day-1]
            if row["day"] != day:
                raise ValueError("unexpected action calendar")
            actions[p["action"]] += 1
            labour[p["action"]] += round(p["tu_spent"]*1000)
            if p["action"] == "fish":
                row["fish_tu"] = round(row.get("fish_tu", 0) + p["tu_spent"], 3)
            elif p["action"] == "eat":
                row["meals"] = row.get("meals", 0) + 1
                row["fish_eaten"] = round(row.get("fish_eaten", 0)+p["fish_before"]-p["fish_after"], 2)
        if not pool or len(rows) != meta["days"]:
            raise ValueError("missing opening or incomplete interval")
    stock = pool["current_stock"]
    capacity = pool["max_stock"]
    for i, row in enumerate(rows):
        ratio = stock / capacity
        rate = pool["regeneration_per_tick"] * pool["seasonal_weights"].get(row["season"], 1)
        net = rate * (4*ratio*(1-ratio) if density else 1)
        expected = min(capacity-stock, net) if i else 0
        if abs(expected-row["added"]) > 1e-6:
            errors.append([row["day"], "regeneration", expected, row["added"]])
        opening = round(stock + row["added"], 6)
        cap = pool["extraction_limit_per_tick"]
        if fraction is not None and (release is None or row["day"] < release):
            cap = min(cap, opening * fraction)
        stock = round(opening - row["removed"], 6)
        if not 0 <= stock <= capacity or row["removed"] > cap + 1e-6:
            errors.append([row["day"], "quota or stock"])
        row.update(opening=opening, closing=stock, limit=cap)
    report = json.loads((directory / "report.json").read_text(encoding="utf8"))
    if round(stock*1e6) != report["pools"]["closing"]["river_town"]:
        errors.append(["terminal stock mismatch"])
    if any([report["errors"], report["human"]["issues"], report["nature"]["errors"], report["pools"]["errors"]]):
        errors.append(["joint audit failed"])
    if abs(sum(r["removed"] for r in rows) - stats["total_catch"]) > 1e-6:
        errors.append(["receipts mismatch"])
    if "--uninhabited" in argv and (actions or stats["total_catch"]):
        errors.append(["unexpected human activity"])
    return dict(seed=meta["seed"], density=density, fraction=fraction, release=release, errors=errors, rows=rows,
                actions=actions, time_tu={k: v/1000 for k,v in labour.items()},
                catch_per_tu=stats["total_catch"]*1000/labour["fish"] if labour["fish"] else None,
                population=report["daily"][-1]["population"], **stats)


if __name__ == "__main__":
    result = verify(Path(sys.argv[1]))
    print(json.dumps(result))
    sys.exit(bool(result["errors"]))
