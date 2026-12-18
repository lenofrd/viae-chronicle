"""Chain recorded health deltas between annual snapshots and check lifecycle boundaries."""
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
import sys
from zipfile import ZipFile
import yaml

from scripts.compare_history import reader
from vale.core.calendar import DAYS_PER_YEAR


def audit(folder):
    with ZipFile(folder / "source.zip") as z:
        t = yaml.safe_load(z.read("config/worlds/brookvale-town-001/agents.yaml"))["tuning"]
    with gzip.open(folder / "day-00001.json.gz") as f:
        agents = json.load(f)["human"]["agents"]
    health = {uid: p["health"] for uid,p in agents.items()}
    birth = {uid: p["birth_tick"] for uid,p in agents.items()}
    disabled, dead = {}, set()
    stages = defaultdict(Counter)
    errors, histories = [], defaultdict(Counter)
    inferred_aging = []
    comparisons = 0
    age_rules = t["aging"]

    def near(x, y):
        return abs(x-y) <= 0.005001

    def record(uid, before, after):
        if not near(health[uid], before):
            errors.append([eid, uid, "health discontinuity", health[uid], before])
        health[uid] = after

    def stage(age):
        return next(x for x in reversed(age_rules["life_stages"]) if age >= x["min_age"])

    sql = """SELECT id,tick,event_type,payload FROM events WHERE tick>1 AND event_type IN
             ('health_recovered','cold_exposure','hunger_damage','illness_day','gather_injury',
              'wildlife_attack','agent_born','agent_aged','agent_incapacitated','capacity_restored',
              'agent_died','agent_action_taken') ORDER BY id"""
    with reader(folder / "events.db") as conn:
        rows = iter(conn.execute(sql))
        row = next(rows, None)
        for path in sorted(folder.glob("day-*.json.gz")):
            day = int(path.name.split("-")[1].split(".")[0])
            if day == 1:
                continue
            while row and row[1] <= day:
                eid, tick, kind, raw = row
                row = next(rows,None)
                p = json.loads(raw)
                uid = p["agent_id"]
                if kind == "agent_born":
                    mother, father = p["mother_id"], p["father_id"]
                    if uid in birth or mother in dead or father in dead:
                        errors.append([eid,"birth"])
                    b = t["birth"]
                    expected = min(p["health_cap"], max(b["newborn_min_health"],
                                   p["parent_mean_health"]*b["newborn_health_parent_ratio"]))
                    if (not near(health[father],p["father_health"])
                            or not near((health[mother]+health[father])/2,p["parent_mean_health"])
                            or not near(expected,p["initial_health"])):
                        errors.append([eid,"parental health"])
                    record(mother,p["mother_health_before"],p["mother_health_after"])
                    birth[uid], health[uid] = tick,p["initial_health"]
                age = (tick-birth[uid])//DAYS_PER_YEAR
                rules = stage(age)
                label = rules["name"]
                if uid in dead:
                    errors.append([eid,uid,"after death"])
                if kind == "agent_action_taken":
                    act = p["action"]
                    if (uid in disabled or (act not in ("eat","rest") and
                            (not rules["work_allowed"] or
                             (rules.get("allowed_actions") and act not in rules["allowed_actions"])))):
                        errors.append([eid,uid,"unavailable",act])
                    stages[label][act] += 1
                    continue
                histories[uid][kind] += 1
                stages[label][kind] += 1
                if kind == "agent_born":
                    continue
                if kind == "health_recovered":
                    if p["after"] <= p["before"]:
                        errors.append([eid,"nonpositive recovery"])
                    record(uid,p["before"],p["after"])
                elif kind == "agent_incapacitated":
                    if p["cause"] == "aging":
                        if age < age_rules["natural_death_min_age"] or health[uid] > age_rules["natural_death_health_threshold"]:
                            errors.append([eid,uid,"early aging"])
                        health[uid] = 0
                    if not near(p["health"],health[uid]) or uid in disabled:
                        errors.append([eid,uid,"incapacity"])
                    disabled[uid] = tick
                elif kind == "agent_died":
                    if uid not in disabled or tick-disabled[uid] < t["death"]["death_grace_ticks"]:
                        errors.append([eid,uid,"grace"])
                    dead.add(uid)
                elif kind == "capacity_restored":
                    disabled.pop(uid)
                    health[uid] = p["health_after"]
                else:
                    # Natural death runs before the winter exposure event. Its
                    # cause is written at the immediately following incapacity.
                    if (kind == "cold_exposure" and health[uid] > 0 and p["health_before"] == 0
                            and p["health_after"] == 0 and row and row[1] == tick
                            and row[2] == "agent_incapacitated"
                            and json.loads(row[3])["agent_id"] == uid
                            and json.loads(row[3])["cause"] == "aging"
                            and age >= age_rules["natural_death_min_age"]
                            and health[uid] <= age_rules["natural_death_health_threshold"]):
                        inferred_aging.append([uid, eid, row[0], health[uid]])
                        health[uid] = 0
                    if kind == "agent_aged" and (age != p["age"] or p["new_stage"] != label):
                        errors.append([eid,uid,"age"])
                    record(uid,p["health_before"],p["health_after"])
            with gzip.open(path) as f:
                snapshot = json.load(f)["human"]["agents"]
            if set(snapshot) != set(birth):
                errors.append([day,"register"])
            for uid,p in snapshot.items():
                comparisons += 1
                if (not near(p["health"],health[uid]) or p["alive"] != (uid not in dead)
                        or p["life_stage"] != stage((min(day,p["died_tick"] or day)-birth[uid])//DAYS_PER_YEAR)["name"]
                           and p["alive"]):
                    errors.append([day,uid,"snapshot",p["health"],health[uid]])
        if row:
            errors.append(["after last checkpoint"])
    return dict(comparisons=comparisons, stages=stages, people=histories,
                inferred_aging=inferred_aging, errors=errors)


if __name__ == "__main__":
    result = audit(Path(sys.argv[1]))
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(bool(result["errors"]))
