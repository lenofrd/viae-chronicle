"""只读汇总 SQLite 事件库。按事件流分别统计社会、生态，不推断跨库因果。"""
import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path


def summarize(conn):
    totals = Counter()
    deaths = Counter()
    birds = Counter()
    harvests = Counter()
    examples = {}
    predation_ticks = []
    harvest_homes = {}
    last = 0
    for tick, kind, raw in conn.execute(
        "SELECT tick, event_type, payload FROM events ORDER BY id"
    ):
        last = max(last, tick)
        totals[kind] += 1
        if kind == "agent_died":
            deaths[json.loads(raw).get("cause", "unknown")] += 1
        elif kind == "wildlife_population_initialized":
            event = json.loads(raw)
            birds["initial"] += event["adults"] + event["juveniles"]
        elif kind in ("wildlife_born", "wildlife_died", "wildlife_predated"):
            event = json.loads(raw)
            if kind == "wildlife_predated":
                predation_ticks.append(tick)
            label = kind if kind != "wildlife_died" else "death_" + event["cause"]
            birds[label] += event["count"]
        elif kind == "agent_action_taken":
            event = json.loads(raw)
            if event.get("action") != "harvest":
                continue
            crop = event.get("crop", "unknown")
            key = f"{crop} moisture={event.get('moisture', 'unknown')}"
            harvests[key] += 1
            if event.get("household_id"):
                harvest_homes.setdefault(tick, set()).add(event["household_id"])
            if key not in examples:
                examples[key] = dict(tick=tick, **{
                    k: event.get(k) for k in (
                        "agent_name", "household_id", "work_node", "expected_yield",
                        f"{crop}_before", f"{crop}_after", "debt_before", "debt_after"
                    )
                })
    return {
        "last_tick": last, "events": sum(totals.values()),
        "event_counts": {k: totals[k] for k in (
            "agent_error", "module_error", "agent_married", "agent_born",
            "agent_died", "irrigation_gear_changed", "vegetation_foraged"
        )},
        "human_deaths": deaths, "bird_counts": birds,
        "predation_tick_range": (
            [min(predation_ticks), max(predation_ticks)] if predation_ticks else None
        ),
        "harvesting_households_by_tick": {t: len(h) for t, h in harvest_homes.items()},
        "harvest_actions": harvests, "first_harvest_by_group": examples,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    args = parser.parse_args()
    uri = args.database.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        print(json.dumps(summarize(conn), ensure_ascii=False, indent=2))
