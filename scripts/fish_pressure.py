"""Fixed fishing attempts from real events. No behavioural response in this experiment."""
from collections import Counter
import json
from math import floor
import sys

from scripts.compare_history import reader
from vale.core.config_loader import load_config


def outcomes(conn, target="river_town"):
    """Pair failure events with refusals in order, including older mislabelled saves."""
    pending = {}
    counts = Counter()
    catch = Counter()
    examples = {}
    sql = """SELECT id,tick,event_type,payload FROM events WHERE event_type IN
             ('resource_harvest_refused','gather_fail','gather_success') ORDER BY id"""
    for eid, tick, kind, raw in conn.execute(sql):
        p = json.loads(raw)
        if p["resource_node"] != target:
            continue
        key = tick, p["agent_id"], p["household_id"]
        if kind == "resource_harvest_refused":
            if key in pending:
                raise ValueError(("unpaired refusal", eid))
            pending[key] = (p["reason"], eid)
            continue
        if kind == "gather_fail":
            result, refusal = pending.pop(key, ("unsuccessful_attempt", None))
            if p.get("reason") not in ("resource_depleted", result):
                raise ValueError(("failure reason", eid, result, p.get("reason")))
            if p.get("reason") == "resource_depleted" and result != "stock_depleted":
                counts["incorrect_depletion_labels"] += 1
        else:
            if key in pending:
                raise ValueError(("receipt after refusal", eid))
            result, refusal = "success", None
            catch[key[2]] += round(p["amount"] * 100)
        counts[result] += 1
        examples.setdefault(result, [tick, refusal, eid])
    if pending:
        raise ValueError(("missing failure", pending))
    return dict(counts=counts, catch_by_household={k: v / 100 for k, v in catch.items()},
                total_catch=sum(catch.values())/100, examples=examples)


def trace(conn):
    cfg = load_config("brookvale-town-001").agents.tuning.gathering.actions["fish"]
    days, demand, catches = {}, Counter(), Counter()
    sql = """SELECT tick,event_type,payload FROM events WHERE event_type IN (
        'weather_changed','resource_pool_initialized','resource_harvested',
        'resource_harvest_refused') ORDER BY id"""
    pool = None
    for tick, kind, raw in conn.execute(sql):
        p = json.loads(raw)
        if kind == "weather_changed":
            days[tick] = p["season"]
        elif p["resource_node"] == cfg.target_node:
            if kind == "resource_pool_initialized":
                pool = p["pool"]
            else:
                demand[tick] += p.get("requested", cfg.output_amount)
                catches[tick] += p.get("amount", 0)
    if not pool or not days or not demand:
        raise ValueError("no fishery evidence")
    return pool, days, demand, catches


def project(data, density, effort):
    pool, days, demand, catches = data
    stock = pool["current_stock"]
    capacity = pool["max_stock"]
    rows = []
    for i, (tick, season) in enumerate(days.items()):
        rate = pool["regeneration_per_tick"] * pool["seasonal_weights"].get(season, 1)
        fraction = stock / capacity
        growth = rate * (4 * fraction * (1 - fraction) if density else 1)
        before = stock
        stock = round(min(capacity, stock + growth), 6) if i else stock
        added = round(stock - before, 6)
        take = floor(min(stock, demand[tick] * effort, pool["extraction_limit_per_tick"]) * 100 + 1e-8) / 100
        stock = round(stock-take, 6)
        if not 0 <= stock <= capacity or abs(before + added - take - stock) > 1e-6:
            raise ValueError((tick, stock))
        if not density and effort == 1 and abs(take - catches[tick]) > 1e-6:
            raise ValueError(("baseline drift", tick, take, catches[tick]))
        rows.append([tick, added, take, stock])
    return dict(density=density, effort=effort, catch=round(sum(r[2] for r in rows), 2),
                first_below_one=next((r[0] for r in rows if r[3] < 1), None),
                closing=stock, rows=rows)


if __name__ == "__main__":
    with reader(sys.argv[1]) as db:
        data = trace(db)
    print(json.dumps([project(data, density, effort) for density in (False, True)
                      for effort in (1, 0.5, 0)]))
