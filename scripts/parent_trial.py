"""Paired ablation of parental health contribution at birth, holding the floor fixed."""
import argparse
import json
from itertools import zip_longest
from pathlib import Path

from scripts.compare_history import reader
from scripts.joint_audit import run


def remove_contribution(cfg):
    cfg.agents.tuning.birth.newborn_health_parent_ratio = 0.0


def first_change(reference, trial):
    sql = "select id,tick,event_type,payload from events where tick<=? order by id"
    with reader(reference / "events.db") as a, reader(trial / "events.db") as b:
        end = b.execute("select max(tick) from events").fetchone()[0]
        for left, right in zip_longest(a.execute(sql, (end,)), b.execute(sql, (end,))):
            if left == right:
                continue
            if not left or not right or left[:3] != right[:3] or left[2] != "agent_born":
                raise ValueError(("unexpected divergence", left and left[:3], right and right[:3]))
            orig, new = json.loads(left[3]), json.loads(right[3])
            h1, h2 = orig.pop("initial_health"), new.pop("initial_health")
            if orig != new or h1 <= h2:
                raise ValueError(("unexpected birth", left[:3]))
            return dict(id=left[0], day=left[1], birth=orig, original=h1, reduced=h2)
    return None


def outcomes(folder, end):
    result = {}
    with reader(folder / "events.db") as db:
        sql = """select id,tick,event_type,payload from events where tick<=? and
                 event_type in ('agent_born','agent_incapacitated','agent_died','capacity_restored')
                 order by id"""
        for eid, day, kind, raw in db.execute(sql, (end,)):
            p = json.loads(raw)
            uid = p["agent_id"]
            if kind == "agent_born":
                result[uid] = dict(birth=[day, p["mother_id"], p["father_id"], p["sex"]],
                                   health=p["initial_health"], events=[])
            elif uid in result:
                result[uid]["events"].append([eid, day, kind, p.get("cause")])
    return result


def compare(reference, trial):
    meta = [json.loads((d / "report.json").read_text(encoding="utf8")) for d in (reference, trial)]
    a, b = meta
    if a["seed"] != b["seed"] or a["days"] < b["days"]:
        raise ValueError("incompatible worlds")
    change = first_change(reference, trial)
    end = b["days"]
    arms = [outcomes(d, end) for d in (reference, trial)]
    shared = {uid: [x, arms[1][uid]] for uid, x in arms[0].items()
              if uid in arms[1] and x["birth"] == arms[1][uid]["birth"]}
    return dict(first_change=change, days=end, seed=a["seed"], matched=shared,
                births=[len(x) for x in arms], population=[x["daily"][end-1]["population"] for x in meta])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("trial", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--seed", type=int, default=20261121)
    parser.add_argument("--days", type=int, default=720)
    args = parser.parse_args()
    if args.reference:
        print(json.dumps(compare(args.reference, args.trial), ensure_ascii=False))
    else:
        run(args.trial, args.seed, args.days, configure=remove_contribution)
