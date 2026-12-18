"""Cross-check annual town, family and nature histories against immutable state files."""
import argparse
from collections import Counter
import csv
import gzip
import json
from pathlib import Path

from scripts.compare_history import reader
from vale.core.calendar import DAYS_PER_YEAR


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def check(source, index):
    history = load(index / "archive.json")
    people = history["people"]
    report = load(source / "report.json")
    social = load(index / "social_history.json")
    habitat = load(index / "habitat.json")
    courses = load(index / "course_audit.json")
    failures = []
    for name, errors in (
        ("human", report["human"]["issues"]), ("pools", report["pools"]["errors"]),
        ("nature", report["nature"]["errors"]), ("modules", report["errors"]),
        ("snapshot", report["snapshot_errors"]), ("households", history["errors"]),
        ("marriages", history["marriages_without_mutual_known"]),
        ("courses", courses["errors"]), ("transactions", social["errors"]),
    ):
        if errors:
            failures.append([name, len(errors), errors[0]])
    if history["digest"] != report["digest"] or len(report["daily"]) != report["days"]:
        raise ValueError("event or calendar mismatch")
    annual, assets, lives = [], [], []
    final = None
    for y, network, habitat_year in zip(history["years"], social["years"], habitat, strict=True):
        day = y["day"]
        with gzip.open(source / f"day-{day:05}.json.gz") as stream:
            final = json.load(stream)
        humans = final["human"]
        agents = humans["agents"]
        homes = humans["households"]
        living = {k: a for k, a in agents.items() if a["alive"]}
        members = {k: v for k, v in homes.items() if v["member_ids"]}
        if len(living) != y["population"] or len(members) != y["households"]:
            failures.append([day, "population"])
        if set(members) != set(network["active_end"]):
            failures.append([day, "household register"])
        seen = set()
        for key, home in members.items():
            ids = home["member_ids"]
            if home["head_id"] not in ids:
                failures.append([day, "head", key])
            for uid in ids:
                if uid in seen or uid not in living or living[uid]["household_id"] != key:
                    failures.append([day, "membership", key, uid])
                seen.add(uid)
            debts = Counter()
            for d in home["debts"]:
                debts[d["resource"]] += round(d["amount"]*100)
            assets.append(dict(day=day, household=key, head=home["head_id"], members=len(ids),
                               holdings={k:home[k] for k in ("grain","fish","meat","vegetable","water",
                                        "cloth","firewood","hardwood","herbs","coin")},
                               debt_cents=dict(debts), fields=home["work_nodes"]))
        if seen != set(living):
            failures.append([day, "unregistered resident"])
        for uid, actor in agents.items():
            spouse = actor["spouse_id"]
            if actor["alive"] and spouse in living and living[spouse]["spouse_id"] != uid:
                failures.append([day, "spouse", uid])
            for parent in (actor["mother_id"], actor["father_id"]):
                if parent and (parent not in agents or uid not in agents[parent]["children_ids"]):
                    failures.append([day, "parent", uid, parent])
        env = final["environment"]
        biomass = sum(x["biomass"] for x in env["vegetation_patches"].values())
        if (abs(biomass-y["vegetation"]) > 1e-5 or y["soil"] != env["soil_water_mm"]
                or y["groundwater"] != env["water_level_ratio"]):
            failures.append([day, "habitat"])
        if day != network["stop"] or day != habitat_year["year"] * DAYS_PER_YEAR:
            failures.append([day, "calendar"])
        annual.append(dict(year=habitat_year["year"], day=day, population=len(living),
                           households=len(members), births=y["flows"].get("agent_born",0),
                           deaths=y["flows"].get("agent_died",0),
                           loans=network["counts"].get("debt_formed",0),
                           trades=network["counts"].get("trade_executed",0),
                           directed_links=len(network["links"]), isolated=sum(len(g)==1 for g in network["groups"]),
                           river_fish=final["wildlife"]["pools"]["river_town"]["current_stock"],
                           well=env["water_sources"]["well"]["current_stock"], soil_mm=y["soil"],
                           rain_mm=y["flows"]["rain_mm"], birds=sum(y["birds"].values()),
                           vegetation_kg=round(biomass,3), forest_pixels=sum(habitat_year["area_px"].get(t,0)
                               for t in ("broadleaf","conifer")), seconds=round(y["seconds"],3), bytes=y["bytes"]))
    if not final or set(people) != set(agents):
        raise ValueError("missing people")

    def generation(uid, ancestors=()):
        if uid in ancestors:
            raise ValueError(("ancestry cycle", uid))
        return 1 + max((generation(i, (*ancestors,uid)) for i in people[uid]["parents"]), default=0)

    for uid, life in people.items():
        actor = agents[uid]
        if (life["died"] != actor["died_tick"] or set(life["children"]) != set(actor["children_ids"])
                or (life["died"] and life["cause"] != actor["death_cause"])):
            failures.append([uid, "life summary"])
        acts = Counter()
        for counts in life["years"].values():
            acts.update(counts)
        lives.append(dict(id=uid, name=actor["name"], generation=generation(uid), sex=actor["sex"],
                          birth=actor["birth_tick"], death=actor["died_tick"], cause=actor["death_cause"],
                          father=actor["father_id"], mother=actor["mother_id"], children=len(life["children"]),
                          first_home=life["first_home"], last_home=actor["household_id"],
                          fishing=acts["fish"], farming=acts["farm"], meals=acts["eat"]))
    with reader(source / "events.db") as db:
        closed = db.execute("SELECT count(*) FROM events WHERE event_type='household_dissolved'").fetchone()[0]
        if closed != len(homes)-len(members):
            failures.append(["closures", closed, len(homes)-len(members)])
    for name, rows in (("years",annual),("lives",lives)):
        with (index / (name+".csv")).open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    (index / "assets.json").write_text(json.dumps(assets,ensure_ascii=False), encoding="utf8")
    summary = dict(days=report["days"], digest=history["digest"], events=report["events"],
                   generations=Counter(x["generation"] for x in lives),
                   deaths=Counter(x["cause"] for x in lives if x["death"] is not None),
                   completed=sum(bool(x["mother"] and x["death"]) for x in lives),
                   parents_born_here=sum(bool(x["mother"] and x["children"]) for x in lives),
                   annual_households=len(assets), closing=annual[-1], errors=failures)
    (index / "audit.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2), encoding="utf8")
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    p.add_argument("index", type=Path)
    a = p.parse_args()
    result = check(a.source, a.index)
    print(len(result["errors"]), result["errors"][:3])
    raise SystemExit(bool(result["errors"]))
