"""Audit observed illness courses and subsequent recovery, retaining censored cases."""
from collections import Counter
from hashlib import blake2b
import json
from math import isclose
from pathlib import Path
import sys

from scripts.compare_history import reader


def audit(path, duration=3, loss=1.0):
    report = json.loads((path / "report.json").read_text(encoding="utf8"))
    episodes, active, awaiting, disabled = [], {}, {}, set()
    errors = []
    sql = """SELECT id,tick,event_type,payload FROM events WHERE event_type IN
             ('illness_day','health_recovered','agent_incapacitated','capacity_restored',
              'agent_died','gather_injury') ORDER BY id"""
    with reader(path / "events.db") as db:
        for eid, day, kind, raw in db.execute(sql):
            p = json.loads(raw)
            uid = p["agent_id"]
            if kind == "agent_incapacitated":
                disabled.add(uid)
            elif kind == "capacity_restored":
                disabled.discard(uid)
            elif kind == "agent_died":
                if uid not in disabled:
                    errors.append([eid, "death without incapacity"])
                if uid in active:
                    active.pop(uid)["outcome"] = "died_during_course"
                for item in awaiting.pop(uid, []):
                    item["outcome"] = "died_before_observed_recovery"
            elif kind == "health_recovered":
                for item in awaiting.pop(uid, []):
                    item.update(outcome="subsequent_health_gain", gain=[day, eid])
            elif kind == "gather_injury":
                item = dict(person=uid, kind=kind, start=[day, eid], outcome="censored")
                episodes.append(item)
                awaiting.setdefault(uid, []).append(item)
            elif kind == "illness_day":
                if uid in disabled:
                    errors.append([eid, "disabled"])
                if p["onset"]:
                    key = f"{report['seed']}/{uid}/{day}".encode()
                    draw = int.from_bytes(blake2b(key, digest_size=8).digest(), "big") / 2**64
                    if uid in active or draw != p["draw"] or draw >= p["risk"]:
                        errors.append([eid, "onset"])
                    active[uid] = dict(person=uid, kind=kind, start=[day, eid],
                                       outcome="unfinished", days=[])
                    episodes.append(active[uid])
                if uid not in active:
                    errors.append([eid, "missing onset"])
                    continue
                item = active[uid]
                item["days"].append([day, eid])
                if (duration - len(item["days"]) != p["days_left"]
                        or not isclose(max(0, p["health_before"] - loss), p["health_after"])):
                    errors.append([eid, "course"])
                if not p["days_left"]:
                    item["outcome"] = "censored"
                    awaiting.setdefault(uid, []).append(active.pop(uid))
    counts = Counter((x["kind"] + "/" + x["outcome"]) for x in episodes)
    return dict(counts=counts, episodes=episodes, errors=errors)


if __name__ == "__main__":
    result = audit(Path(sys.argv[1]))
    print(json.dumps(result, ensure_ascii=False))
    if result["errors"]:
        raise ValueError(result["errors"][:3])
