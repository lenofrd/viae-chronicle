"""Describe food and water at incapacity and the previous day's observed actions."""
from collections import Counter
from pathlib import Path
import json
import sys
from zipfile import ZipFile
import yaml
from scripts.compare_history import reader


def audit(folder):
    with ZipFile(folder / "source.zip") as z:
        tuning = yaml.safe_load(z.read("config/worlds/brookvale-town-001/agents.yaml"))["tuning"]
    cooking = tuning["water"]["water_per_meal"]
    counts, cases = Counter(), []
    with reader(folder / "events.db") as db:
        rows = db.execute("""select id,tick,payload from events
                           where event_type='agent_incapacitated' order by id""")
        for eid,day,raw in rows:
            p = json.loads(raw)
            if p["cause"] != "starvation":
                continue
            stock, water = p["household_food_stock"],p["household_water"]
            key = ("at_least_one" if stock >= 1 else "below_one") + ("/water" if water>=cooking else "/dry")
            counts[key] += 1
            prev = []
            for act,action in db.execute("""select id,payload from events where
                           tick=? and event_type='agent_action_taken' order by id""",(day-1,)):
                a = json.loads(action)
                if a["agent_id"] == p["agent_id"]:
                    prev.append(dict(event=act,action=a["action"],water=a["water_before"],
                                     hunger=a["hunger_before"],spent=a["tu_spent"],
                                     grain=a["grain_before"],fish=a["fish_before"]))
            cases.append(dict(event=eid,day=day,person=p["agent_id"],family=p["household_id"],
                              stock=stock,water=water,previous=prev))
        maximum,penalties = db.execute("""select max(json_extract(payload,'$.after')),
              sum(json_extract(payload,'$.efficiency_active')) from events
              where event_type='agent_fatigue_settled'""").fetchone()
    return dict(counts=counts, cooking=cooking, max_fatigue=maximum, active_fatigue_records=penalties,
                cases=cases)


if __name__ == "__main__":
    print(json.dumps(audit(Path(sys.argv[1])),ensure_ascii=False))
