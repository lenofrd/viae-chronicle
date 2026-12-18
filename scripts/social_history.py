"""Annual household exchange networks. A link records a transaction, not intent."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

from scripts.compare_history import reader
from vale.core.calendar import DAYS_PER_YEAR


def components(nodes, edges):
    adjacency = {key: set() for key in nodes}
    for a, b in edges:
        adjacency[a].add(b)
        adjacency[b].add(a)
    groups = []
    while adjacency:
        todo = [next(iter(adjacency))]
        group = []
        while todo:
            key = todo.pop()
            if key in adjacency:
                group.append(key)
                todo.extend(adjacency.pop(key))
        groups.append(sorted(group))
    return sorted(groups, key=lambda g: (-len(g), g))


def audit(source):
    meta = json.loads((source / "report.json").read_text(encoding="utf8"))
    active, past, errors, annual = set(), set(), [], []
    sql = """SELECT id,tick,event_type,payload FROM events WHERE event_type IN
             ('household_registered','household_split','household_dissolved','trade_executed',
              'debt_formed','debt_written_off','debt_forgiven','debt_defaulted','debt_collected',
              'debt_repaid','household_work_plan_created') ORDER BY id"""
    with reader(source / "events.db") as db:
        rows = iter(db.execute(sql))
        row = next(rows, None)
        for start in range(1, meta["days"] + 1, DAYS_PER_YEAR):
            stop = min(start + DAYS_PER_YEAR - 1, meta["days"])
            nodes, edges, counts = active.copy(), defaultdict(list), Counter()
            losses = defaultdict(Counter)
            while row and row[1] <= stop:
                eid, day, kind, raw = row
                row = next(rows, None)
                p = json.loads(raw)
                counts[kind] += 1
                if kind in ("household_registered", "household_split"):
                    key = p.get("new_household_id") or p["household_id"]
                    active.add(key)
                    nodes.add(key)
                elif kind == "household_dissolved":
                    active.discard(p["household_id"])
                elif kind in ("debt_forgiven", "debt_written_off"):
                    losses[p["creditor_household_id"]][p["resource"]] += round(100 * p["amount"])
                elif kind in ("trade_executed", "debt_formed"):
                    if kind == "trade_executed":
                        a, b = p["seller_household_id"], p["buyer_household_id"]
                        for side, sign in (("seller", 1), ("buyer", -1)):
                            old, new = p[side+"_inv_before"], p[side+"_inv_after"]
                            for item in old.keys() | new.keys():
                                delta = round(100 * (new.get(item, 0)-old.get(item, 0)))
                                due = sign * ((p["take_qty"] if item == p["take_item"] else 0)
                                              - (p["give_qty"] if item == p["give_item"] else 0))
                                if delta != round(100*due):
                                    errors.append([eid, side, item, delta, due])
                    else:
                        a, b = p["creditor_household_id"], p["debtor_household_id"]
                    if a == b or a not in active or b not in active:
                        errors.append([eid, "parties", a, b])
                    nodes.update((a, b))
                    edges[a, b].append([day, eid, kind])
            annual.append(dict(start=start, stop=stop, counts=counts, active_end=sorted(active),
                               groups=components(nodes, edges), lost_claims_cents=losses,
                               repeated_directions=len(past.intersection(edges)),
                               links=[[a,b,r] for (a,b),r in edges.items()]))
            past.update(edges)
    return dict(seed=meta["seed"], years=annual, errors=errors)


if __name__ == "__main__":
    result = audit(Path(sys.argv[1]))
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(bool(result["errors"]))
