"""Find possible care windows using end-of-day balances and actual household actions."""
from collections import defaultdict
import gzip
import json
from pathlib import Path
import sys

from scripts.compare_history import reader
from vale.domains.society.agents.demographics import age_years


def audit(directory):
    with gzip.open(directory / "ledger.json.gz") as stream:
        ledger = json.load(stream)
    active = defaultdict(set)
    spare = {}
    for tick, who, job, *_, spent, left, idle, reserve in ledger["routes"]:
        if left is not None:
            spare[tick, who] = left + idle
        elif job == "market":
            spare[tick, who] = spare.get((tick, who), 0) - spent
    meals = defaultdict(list)
    cases = []
    with reader(directory / "events.db") as db:
        sql = """SELECT id,tick,event_type,payload FROM events
                 WHERE event_type IN ('agent_action_taken','agent_died','agent_incapacitated')
                 ORDER BY id"""
        onset = {}
        for event, day, kind, raw in db.execute(sql):
            p = json.loads(raw)
            uid = p["agent_id"]
            home = p["household_id"]
            if kind == "agent_action_taken":
                if age_years(ledger["births"][uid], day) >= ledger["age"]:
                    active[day, home].add(uid)
                if p["action"] == "eat":
                    meals[uid].append([day, event])
            elif kind == "agent_incapacitated":
                onset[uid] = (day, event, home, p["household_food_stock"])
            elif p["cause"] == "starvation":
                first, start_event, original, stock = onset[uid]
                if first != p["incapacitated_tick"] or original != home:
                    raise ValueError((uid, onset[uid], event))
                days = []
                for tick in range(first, day):
                    h = ledger["homes"][str(tick)].get(home)
                    if h is None:
                        raise ValueError((uid, tick, home))
                    food = sum(h[f] for f in ledger["fields"])
                    minor = age_years(ledger["births"][uid], tick) < ledger["age"]
                    cost = round(100 * ledger["cost"] * (ledger["minor"] if minor else 1))
                    others = sorted(active[tick, home] - {uid})
                    time = {who: round(spare.get((tick, who), 0), 3) for who in others}
                    days.append(dict(day=tick, food=food, cost=cost, water=h["water"], actors=others,
                                     spare_tu=time,
                                     possible=bool(others and food >= cost and h["water"] >= round(100*ledger["water"]))))
                cases.append(dict(person=uid, home=home, onset=start_event, death=event,
                                  food_at_onset=stock, food_at_death=p["household_food_stock"],
                                  last_eat=meals[uid][-1:] or None, days=days))
    return cases


if __name__ == "__main__":
    print(json.dumps(audit(Path(sys.argv[1]))))
