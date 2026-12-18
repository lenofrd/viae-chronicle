"""Check first sensitivity to the personal production weight, matching the actual action slot."""
from collections import Counter
import json
import sys
from pathlib import Path

from scripts.compare_history import reader
from vale.domains.society.agents.perception import drive


def winner(record, field, time):
    scores = {}
    for name, item in record["options"].items():
        if item == "infeasible" or item["time"] > time + 1e-9:
            continue
        scores[name] = item[field] + (record["bonus"] if name == record["task"] else 0)
    return max(scores, key=scores.get, default=None)


def verify(folder):
    meta = json.loads((folder/"inputs.json").read_text(encoding="utf8"))
    cmd = meta["command"]
    spread = float(cmd[cmd.index("--drive-spread")+1])
    records = json.loads((folder/"preferences.json").read_text(encoding="utf8"))
    matches = {}
    directions = Counter()
    with reader(folder/"events.db") as db:
        for person, record in records.items():
            day, slot = record["day"], record["slot"]
            hits = []
            for eid,raw in db.execute("SELECT id,payload FROM events WHERE tick=? AND event_type='agent_action_taken'",(day,)):
                p = json.loads(raw)
                if p["agent_id"] == person and p["slot"] == slot:
                    hits.append((eid,p))
            if len(hits) != 1 or hits[0][1]["action"] != record["chosen"]:
                raise ValueError(("event mismatch",person,day,slot))
            eid,p = hits[0]
            if record["factor"] != 1 + spread*drive(meta["seed"], person):
                raise ValueError(("wrong disposition", eid))
            if record["chosen"] == record["neutral"]:
                raise ValueError(("not a switch", eid))
            for field,expected in (("score","chosen"),("common","neutral")):
                if winner(record,field,record["time"]) != record[expected]:
                    raise ValueError(("choice inconsistent", eid,field))
            matches[person] = dict(event=eid,name=p["agent_name"],day=day,score=record["factor"],
                                   action=record["chosen"],common=record["neutral"],
                                   less_time=record["less_time"])
            directions[record["neutral"]+"->"+record["chosen"]] += 1
    if not matches:
        raise ValueError("no sensitivity observed")
    return dict(first_per_person=matches, counts=directions,
                time_changes=sum(x["action"]!=x["less_time"] for x in matches.values()))


if __name__ == "__main__":
    print(json.dumps(verify(Path(sys.argv[1])),ensure_ascii=False))
