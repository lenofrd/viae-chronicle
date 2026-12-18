"""Experimental evening feeding after return home. Only use unspent time."""
import argparse
import json
from functools import partial
from pathlib import Path

from scripts.joint_audit import run
from scripts.compare_history import reader
from vale.domains.society.agents.demographics import age_years


def feed(world, agents, *, duration):
    t = world.config.agents.tuning
    day = world.current_tick
    people = world.state.human.agents
    patients = [a for a in people.values() if a.alive and a.incapacitated and a.death_cause == "starvation"]
    if not patients:
        return
    available = agents._available_tu.copy()
    for market in world.event_log.by_type_at_tick("market_day_summary", day):
        for visit in market["payload"]["participants"]:
            uid = visit["agent_id"]
            available[uid] = available.get(uid, 0) - visit["travel_tu"]
    fields = t.physiology.food_fields
    for a in sorted(patients, key=lambda x: (x.incapacitated_tick, x.agent_id)):
        home = world.state.human.households[a.household_id]
        if a.hunger < t.health.health_recovery_hunger_threshold or a.location != home.home_node:
            continue
        minor = age_years(a.birth_tick, day) < t.dependency.max_age
        cost = round(t.physiology.eat_grain_cost * (t.consumption.minor_food_share if minor else 1), 2)
        if cost <= 0 or round(sum(getattr(home, f) for f in fields), 2) < cost or home.water < t.water.water_per_meal:
            continue
        helpers = [p for p in home.member_ids if people[p].alive and not people[p].incapacitated
                   and people[p].location == home.home_node and available.get(p, 0) >= duration
                   and age_years(people[p].birth_tick, day) >= t.dependency.max_age]
        if not helpers:
            continue
        helper = min(helpers, key=lambda p: (-available[p], p))
        available[helper] -= duration
        event = dict(helper=helper, duration=duration, remaining=available[helper], home_node=home.home_node,
                     agent_id=a.agent_id, household_id=a.household_id, action="eat", hunger_before=a.hunger)
        for f in (*fields, "water"):
            event[f+"_before"] = getattr(home, f)
        left = cost
        for f in sorted(fields, key=lambda f: getattr(home, f) < cost):
            take = min(left, getattr(home, f))
            setattr(home, f, round(getattr(home, f)-take, 2))
            left = round(left-take, 2)
        home.water = round(home.water-t.water.water_per_meal, 2)
        a.hunger = max(0, a.hunger-t.physiology.eat_hunger_reduction)
        for f in (*fields, "water"):
            event[f+"_after"] = getattr(home, f)
        world.event_log.append(day, "assisted_meal", dict(event, hunger_after=a.hunger))
        agents._recover_health(world, a, t)
        if a.health > t.death.incapacitation_health_threshold:
            a.incapacitated = False
            a.incapacitated_tick = a.death_cause = None
            world.event_log.append(day, "capacity_restored", dict(agent_id=a.agent_id, helper=helper))


def compare_care(base, trial):
    """Restrict individual comparisons to people already born before intervention."""
    with reader(base / "events.db") as old, reader(trial / "events.db") as new:
        for directory in (base, trial):
            report = json.loads((directory / "report.json").read_text(encoding="utf8"))
            if directory == base:
                seed, days = report["seed"], report["days"]
            elif (seed, days) != (report["seed"], report["days"]):
                raise ValueError("incompatible trials")
        sql = "SELECT tick,event_type,payload FROM events ORDER BY id"
        baseline = old.execute(sql)
        population = set()
        for index, (tick, kind, raw) in enumerate(new.execute(sql), 1):
            if kind == "assisted_meal":
                break
            if next(baseline, None) != (tick, kind, raw):
                raise ValueError(f"pre-treatment divergence at {index}")
            if kind in ("agent_born", "agent_action_taken", "agent_incapacitated"):
                population.add(json.loads(raw)["agent_id"])
        else:
            raise ValueError("no intervention")

        def events(db, event):
            return [(day, json.loads(payload)) for day, payload in db.execute(
                "SELECT tick,payload FROM events WHERE event_type=? ORDER BY id", (event,))]

        deaths = [{p["agent_id"]: day for day, p in events(db, "agent_died")} for db in (old, new)]
        assisted = events(new, "assisted_meal")
        helpers = {p["helper"] for _, p in assisted}
        patients = {p["agent_id"] for _, p in assisted}
        restored = events(new, "capacity_restored")
        changes = []
        for uid in sorted(population):
            before, after = (d.get(uid) for d in deaths)
            if before != after or uid in patients:
                changes.append(dict(person=uid, before=before, after=after,
                                    helper=uid in helpers, patient=uid in patients))
        return dict(first_day=tick, identical_events=index-1, meals=len(assisted),
                    patients=len(patients), restorations=len(restored),
                    restored_people=len({p["agent_id"] for _, p in restored}), changes=changes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--duration", type=float, default=1)
    parser.add_argument("--seed", type=int, default=20261121)
    parser.add_argument("--days", type=int, default=720)
    parser.add_argument("--compare", type=Path, help="read the output and compare against this baseline")
    args = parser.parse_args()
    if args.compare:
        print(json.dumps(compare_care(args.compare, args.output)))
        raise SystemExit
    if args.duration <= 0:
        parser.error("duration must be positive")
    run(args.output, args.seed, args.days, after_agents=partial(feed, duration=args.duration))
