"""Reconcile local pool flows with household receipts in a saved world."""
from collections import Counter
import json
from pathlib import Path
import sqlite3
import sys


def reconcile_pools(conn):
    stocks, kinds, limits = {}, {}, {}
    extracted, receipts, growth = Counter(), Counter(), Counter()
    errors = []
    sql = """SELECT id,tick,event_type,payload FROM events
             WHERE event_type IN ('resource_pool_initialized','resource_harvested',
                                  'resource_regenerated','gather_success') ORDER BY id"""
    for event, day, kind, raw in conn.execute(sql):
        p = json.loads(raw)
        node = p["resource_node"]
        if kind == "resource_pool_initialized":
            pool = p["pool"]
            if node in stocks:
                errors.append([event, node, "duplicate opening"])
            stocks[node] = round(pool["current_stock"] * 1e6)
            kinds[node] = pool["resource_type"]
            limits[node] = round(pool["max_stock"] * 1e6)
            continue
        amount = round(p["amount"] * 1e6)
        if amount < 0:
            errors.append([event, node, "negative amount"])
        if kind == "resource_regenerated":
            growth[node] += amount
        else:
            key = day, node, p["agent_id"], p["household_id"], amount
            if kind == "gather_success":
                receipts[key] += 1
                outputs = {"game": ("meat",), "herbs_and_hardwood": ("herbs", "hardwood")}
                if round((p["output_after"]-p["output_before"]) * 1e6) != amount or (
                        p["output_field"] not in outputs.get(kinds[node], (kinds[node],))):
                    errors.append([event, node, "receipt", p["output_field"], kinds[node], amount])
                continue
            extracted[key] += 1
            amount = -amount
        if stocks[node] != round(p["stock_before"] * 1e6):
            errors.append([event, node, "opening", stocks[node], p["stock_before"]])
        stocks[node] += amount
        if not 0 <= stocks[node] <= limits[node] or stocks[node] != round(p["stock_after"] * 1e6):
            errors.append([event, node, "closing", stocks[node], p["stock_after"]])
    for key in sorted(extracted.keys() | receipts.keys()):
        if extracted[key] != receipts[key]:
            errors.append(["transfer", key, extracted[key], receipts[key]])
    return dict(errors=errors, units="millionths", closing=stocks, growth=growth,
                transfers=extracted.total(), kinds=kinds)


if __name__ == "__main__":
    db = Path(sys.argv[1]).resolve()
    conn = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
    try:
        result = reconcile_pools(conn)
    finally:
        conn.close()
    print(json.dumps(result))
    sys.exit(bool(result["errors"]))
