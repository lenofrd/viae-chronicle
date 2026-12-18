"""Compare one changed family rule using both household holdings and personal choices."""
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
import sys

from scripts.compare_history import reader


def track(folder):
    meta = json.loads((folder / "branch.json").read_text(encoding="utf8"))
    with gzip.open(folder / f"day-{meta['end']:05}.json.gz") as f:
        human = json.load(f)["human"]
    sql = """select id,tick,event_type,payload from events where id>? and event_type in
             ('agent_action_taken','household_split','agent_died','agent_born','debt_formed')
             order by id"""
    records, actions = [], defaultdict(list)
    with reader(folder / "events.db") as db:
        for eid,day,kind,raw in db.execute(sql,(meta["prefix"],)):
            p = json.loads(raw)
            if kind == "household_split":
                records.append(dict(event=eid, day=day, split=p))
            if kind == "agent_action_taken":
                actions[p["household_id"]].append(dict(event=eid, day=day, actor=p["agent_id"],
                        name=p["agent_name"], action=p["action"], slot=p["slot"], water=p["water_before"],
                        grain=p["grain_before"], fish=p["fish_before"]))
    if len(records)!=1:
        raise ValueError(("need a single split in the observed period", len(records)))
    s = records[0]["split"]
    targets = [s["source_household_id"],s["new_household_id"]]
    for asset,amount in s["assets_before"].items():
        if round(100*amount)!=round(100*s["source_assets_after"][asset])+round(100*s["new_assets"][asset]):
            raise ValueError(("split mismatch",asset))
    return meta,records[0],{h:human["households"][h] for h in targets},actions


def compare(a,b):
    ma,sa,ha,acts_a = track(a)
    mb,sb,hb,acts_b = track(b)
    for key in ("seed","start","end","prefix"):
        if ma[key]!=mb[key]:
            raise ValueError(key)
    if not ma["matched"] or ma["split_ratio"] is not None or mb["split_ratio"] is None:
        raise ValueError("unexpected arms")
    if sa["day"]!=sb["day"] or ha.keys()!=hb.keys() or sa["split"]["members"]!=sb["split"]["members"]:
        raise ValueError("different families")
    with reader(a / "events.db") as left, reader(b / "events.db") as right:
        sql = "select id,tick,event_type,payload from events where id>? order by id"
        for x,y in zip(left.execute(sql,(ma["prefix"],)),right.execute(sql,(mb["prefix"],)),strict=True):
            if x!=y:
                if x[:3]!=y[:3] or x[1]!=sa["day"] or x[2] not in ("household_registered","household_split"):
                    raise ValueError(("pre-split drift",x[:3],y[:3]))
                first = x[0]
                break
        else:
            raise ValueError("no difference")
    homes = {}
    for home in ha:
        def decisions(mapping):
            return {(x["day"],x["actor"],x["slot"]):x for x in mapping[home] if x["event"]>sa["event"]}
        aa,bb = decisions(acts_a),decisions(acts_b)
        changes = {}
        for key,x in aa.items():
            if key in bb and x["action"]!=bb[key]["action"]:
                changes.setdefault(x["actor"], [x,bb[key]])
        outcomes = []
        for house,record in ((ha[home],aa),(hb[home],bb)):
            loans = Counter()
            for d in house["debts"]:
                loans[d["resource"]] += round(100*d["amount"])
            outcomes.append(dict(holdings={k:house[k] for k in sa["split"]["assets_before"]},
                                 loans_cents=loans, actions=Counter(x["action"] for x in record.values())))
        homes[home] = dict(first_changes=changes,outcomes=outcomes)
    return dict(arms=[ma,mb], first_change=first, splits=[sa,sb], homes=homes)


if __name__ == "__main__":
    print(json.dumps(compare(*map(Path,sys.argv[1:])),ensure_ascii=False))
