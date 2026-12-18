"""Reconstruct household membership and annual histories from a completed joint run."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

from scripts.compare_history import reader
from vale.core.calendar import DAYS_PER_YEAR


def reconstruct(directory):
    report = json.loads((directory / "report.json").read_text(encoding="utf8"))
    people, families, living = {}, {}, {}
    errors, years = [], []
    counters = Counter()
    unknown = []
    counts = defaultdict(Counter)
    sql = """SELECT id,tick,event_type,payload FROM events WHERE event_type IN (
        'agent_born','agent_died','agent_incapacitated','capacity_restored','agent_aged',
        'agent_married','household_registered','household_dissolved','household_split',
        'household_member_registered','household_member_transferred','household_head_changed','catchment_balance',
        'trade_executed','debt_formed','debt_written_off','resource_harvested',
        'wildlife_born','wildlife_died','wildlife_predated','wildlife_migrated') ORDER BY id"""
    with reader(directory / "events.db") as db:
        stream = iter(db.execute(sql))
        row = next(stream, None)
        for i, day in enumerate(report["daily"], 1):
            tick = day["day"]
            while row and row[1] == tick:
                eid, _, kind, raw = row
                row = next(stream, None)
                p = json.loads(raw)
                hid = p.get("household_id")
                uid = p.get("agent_id")
                ref = [tick, eid, kind]
                if kind == "catchment_balance":
                    counters["rain_mm"] += p["rain"]
                    if p["level"] != day["groundwater"] or p["soil"] != day["soil"]:
                        errors.append([ref, "water"])
                    continue
                counters[kind] += 1
                if kind.startswith("wildlife_"):
                    if kind == "wildlife_migrated":
                        counts["migration_" + p["direction"]][p["species_id"]] += p["adults"] + p["juveniles"]
                    else:
                        species = p["prey_species"] if kind == "wildlife_predated" else p["species_id"]
                        counts[kind][species] += p["count"]
                    continue
                if kind == "resource_harvested":
                    counts["harvest"][p["resource_node"]] += p["amount"]
                    continue
                if kind == "household_registered":
                    if hid in families:
                        errors.append([ref, "duplicate household"])
                    families[hid] = dict(home=p["home_node"], head=p["head_id"], events=[ref], closed=None)
                    uid = p["head_id"]
                    if uid in living:  # registration precedes the split event
                        continue
                elif kind == "household_head_changed":
                    families[hid]["head"] = p["new_head_id"]
                    people[p["new_head_id"]]["events"].append(ref)
                elif kind == "household_dissolved":
                    if families[hid]["closed"] is not None:
                        errors.append([ref, "duplicate dissolution", hid])
                    families[hid]["closed"] = tick
                    if hid in living.values():
                        errors.append([ref, "occupied dissolution", hid])
                elif kind in ("household_member_transferred", "household_split"):
                    source = p["source_household_id"]
                    target = p.get("target_household_id", p.get("new_household_id"))
                    for member in ([uid] if kind == "household_member_transferred" else [m["id"] for m in p["members"]]):
                        if living.get(member) != source:
                            errors.append([ref, "wrong source", member])
                        living[member] = target
                        people[member]["events"].append(ref)
                    for h in (source, target):
                        families[h]["events"].append(ref)
                    if kind == "household_member_transferred":
                        families[source]["head"] = p["source_head_after"]
                        families[target]["head"] = p["target_head_after"]
                    if sorted(p["source_members_after"]) != sorted(k for k, h in living.items() if h == source):
                        errors.append([ref, "source members", source])
                    continue
                if kind in ("household_registered", "household_member_registered", "agent_born"):
                    if uid in people:
                        errors.append([ref, "duplicate person", uid])
                    living[uid] = hid
                    people[uid] = dict(first_home=hid, born=p.get("birth_tick"), died=None,
                                       parents=[p[k] for k in ("father_id", "mother_id") if p.get(k)],
                                       events=[])
                if kind == "agent_died":
                    if living.pop(uid, None) != hid:
                        errors.append([ref, "wrong final household", uid])
                    people[uid].update(died=tick, cause=p["cause"])
                if kind == "agent_married":
                    people[p["spouse_id"]]["events"].append(ref)
                    if len(p["acquaintance"]) != 2 or not all(v["known"] for v in p["acquaintance"].values()):
                        unknown.append(ref)
                if uid in people and (kind.startswith("agent_") or kind in (
                        "capacity_restored", "household_registered", "household_member_registered")):
                    people[uid]["events"].append(ref)
                if hid in families and kind != "household_registered":
                    families[hid]["events"].append(ref)
            if len(living) != day["population"]:
                errors.append([tick, "population", len(living), day["population"]])
            for hid, household in families.items():
                if household["closed"] is None and living.get(household["head"]) != hid:
                    if "first_invalid_day" not in household:
                        household["first_invalid_day"] = tick
                        errors.append([tick, "missing resident head", hid, household["head"]])
                if household["closed"] is not None and hid in living.values():
                    errors.append([tick, "closed household occupied", hid])
            if i % DAYS_PER_YEAR == 0 or i == report["days"]:
                years.append(dict(**day, households=len(set(living.values())), flows=dict(counters),
                                  by_type={k: dict(v) for k, v in counts.items()}))
                counters.clear()
                counts.clear()
        if row or len(report["daily"]) != report["days"]:
            raise ValueError("incomplete calendar")
    return dict(seed=report["seed"], digest=report["digest"], years=years, people=people,
                families=families, living=living, errors=errors, marriages_without_mutual_known=unknown)


if __name__ == "__main__":
    result = reconstruct(Path(sys.argv[1]))
    print(json.dumps(result))
    sys.exit(bool(result["errors"]))
