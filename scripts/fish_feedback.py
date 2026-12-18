"""Find matched requests where a binding quota later preserves a household's catch."""
import json
from pathlib import Path
import sys
from zipfile import ZipFile

from scripts.compare_history import reader
from scripts.fish_account import verify


def receipt(db, event):
    eid, actor, home, amount = event
    tick, raw = db.execute("SELECT tick,payload FROM events WHERE id=?", (eid,)).fetchone()
    p = json.loads(raw)
    kind = "gather_success" if amount else "gather_fail"
    rid, payload = db.execute(
        "SELECT id,payload FROM events WHERE tick=? AND id>? AND event_type=? ORDER BY id LIMIT 1",
        (tick, eid, kind)).fetchone()
    r = json.loads(payload)
    if (actor, home, "river_town") != (r["agent_id"], r["household_id"], r["resource_node"]):
        raise ValueError(("unmatched receipt", eid, rid))
    if amount and (r["output_field"] != "fish" or round(r["output_after"]-r["output_before"], 2) != amount):
        raise ValueError(("incorrect inventory", rid))
    return dict(day=tick, event=eid, result=rid, request=p["requested"], amount=amount,
                stock_before=p.get("stock_before", p.get("stock")), success_rate=r["success_rate"])


def compare(limited, control, empty=None, release=None):
    with ZipFile(limited / "source.zip") as a, ZipFile(control / "source.zip") as b:
        changed = [k for k in sorted(set(a.namelist()) | set(b.namelist()))
                   if k not in a.namelist() or k not in b.namelist() or a.read(k) != b.read(k)]
    # These offline readers are never imported by fish_trial or joint_audit.
    if set(changed) - {"scripts/fish_pressure.py", "scripts/fish_account.py", "scripts/fish_feedback.py",
                       "scripts/history_index.py"}:
        raise ValueError(("inputs differ", changed))
    left, right = verify(limited), verify(control)
    if (left["seed"] != right["seed"] or not left["density"] or not right["density"]
            or left["fraction"] is None or right["fraction"] is not None or left["errors"] or right["errors"]):
        raise ValueError("expected audited, paired density trials")
    losses, reversals = {}, {}
    with reader(limited / "events.db") as a, reader(control / "events.db") as b:
        weather = "SELECT tick,payload FROM events WHERE event_type='weather_changed' ORDER BY id"
        if list(a.execute(weather)) != list(b.execute(weather)):
            raise ValueError("weather drift")
        for x, y in zip(left["rows"], right["rows"], strict=True):
            if x["day"] != y["day"]:
                raise ValueError("calendar drift")
            for e, f in zip(x["events"], y["events"]):
                key = tuple(e[1:3])
                if key != tuple(f[1:3]) or e[3] == f[3] or key in reversals:
                    continue
                if e[3] < f[3] and key in losses:
                    continue
                if e[3] > f[3] and (key not in losses or y["opening"] >= 0.01):
                    continue
                l, r = receipt(a, e), receipt(b, f)
                if l["request"] != r["request"] or l["success_rate"] != r["success_rate"]:
                    continue
                if l["amount"] < r["amount"] and x["removed"] + 0.01 > x["limit"]:
                    losses[key] = [l, r]
                elif l["amount"] > r["amount"] and l["day"] > losses[key][0]["day"]:
                    reversals[key] = dict(actor=key[0], household=key[1], earlier=losses[key], later=[l, r],
                                          lag=l["day"]-losses[key][0]["day"])
    checks = {}
    for label, path in (("empty", empty), ("release", release)):
        if path is None:
            continue
        other = verify(path)
        if other["errors"] or not other["density"] or other["seed"] != left["seed"]:
            raise ValueError(("unmatched trial", path))
        with reader(limited / "events.db") as a, reader(path / "events.db") as b:
            inputs = """SELECT tick,event_type,payload FROM events WHERE event_type IN
                ('weather_changed','resource_pool_initialized','water_source_initialized',
                 'vegetation_patch_initialized','wildlife_population_initialized') ORDER BY id"""
            if list(a.execute(inputs)) != list(b.execute(inputs)):
                raise ValueError(("initial conditions or weather differ", path))
            if label == "release":
                cutoff = other["release"]
                if not cutoff or other["fraction"] != left["fraction"]:
                    raise ValueError("wrong release conditions")
                prefix = "SELECT tick,event_type,payload FROM events WHERE tick<? ORDER BY id"
                for i, (x, y) in enumerate(zip(a.execute(prefix, (cutoff,)), b.execute(prefix, (cutoff,)),
                                                strict=True), 1):
                    if x != y:
                        raise ValueError(("pre-release drift", i))
                checks["identical_before_release"] = i
            elif other["population"] or other["actions"]:
                raise ValueError("inhabited natural control")
        checks[label] = dict(catch=other["total_catch"], population=other["population"],
                             closing=other["rows"][-1]["closing"], release=other["release"],
                             low_days=[r["day"] for r in other["rows"] if r["closing"] < 0.01])
    return dict(seed=left["seed"], changed_files=changed, order=["limited", "control"], checks=checks,
                catch=[left["total_catch"], right["total_catch"]],
                population=[left["population"], right["population"]], reversals=list(reversals.values()))


if __name__ == "__main__":
    print(json.dumps(compare(*(Path(arg) for arg in sys.argv[1:]))))
