"""一次秋后迁居实验。用 python -m scripts.move_experiment 运行。"""
import argparse
from collections import Counter
import json
from math import ceil

from scripts.food_experiment import simulate
from vale.core.calendar import DAYS_PER_YEAR
from vale.domains.society.agents import SpatialIndex
from vale.domains.society.agents.demographics import age_years
from vale.domains.society.governance import (
    cast_council_vote, propose_council_decision, register_representative,
)
from vale.domains.society.households import household_members
from vale.domains.society.land import relocate_household


FOCUS = "hh_home_wealthy_04"
REVIEW = DAYS_PER_YEAR // 2 + 31


class MoveTrial:
    def __init__(self, mode):
        self.mode = mode
        self.moves = []
        self.applicants = []
        self.tracked = set()
        self.focus = set()

    def __call__(self, world, homes, need):
        if world.current_tick != REVIEW:
            return
        human = world.state.human
        tuning = world.config.agents.tuning
        fields = tuning.physiology.food_fields
        roads = SpatialIndex(world.config.spatial)
        river = tuning.gathering.actions["fish"].target_node
        fish = tuning.action.tu_cost["fish"]
        window = world.config.natural_params.climate_evolution.seasons["autumn"].work_window_tu
        horizon = DAYS_PER_YEAR + DAYS_PER_YEAR // 2 + 1 - REVIEW

        def fishing_time(node):
            return round(2 * roads.travel_tu(node, river) + fish, 6)

        occupied = {h.home_node for h in homes}
        options = []
        for building in human.buildings.values():
            if (building.building_type != "dwelling" or building.status != "vacant"
                    or building.owner_type != "collective" or building.condition <= 0):
                continue
            parcel = human.land_parcels[building.parcel_id]
            node = parcel.spatial_node_id
            if (node not in occupied and parcel.owner_type == "collective"
                    and parcel.land_use == "residential" and not parcel.contested
                    and not parcel.attributes.get("restricted") and fishing_time(node) <= window
                    and 2 * roads.travel_tu(node, "well") + tuning.action.tu_cost["collect_water"] <= window):
                options.append((fishing_time(node), node, parcel.parcel_id))
        self.vacancies = len(options)
        reps = {}
        candidates = []
        for h in homes:
            adults = [a for a in household_members(world, h) if a.alive and not a.incapacitated
                      and age_years(a.birth_tick, REVIEW) >= 18]
            if not adults:
                continue
            key = h.household_id
            reps[key] = adults[0].agent_id
            stock = sum(round(getattr(h, f) * 100) for f in fields)
            coverage = stock / need[key]
            if key == FOCUS:
                self.focus.update(h.member_ids)
            if coverage < horizon and fishing_time(h.home_node) > window:
                candidates.append((coverage, key, stock))
                self.tracked.update(h.member_ids)
        self.applicants = [key for _, key, _ in sorted(candidates)]
        if self.mode == "stay" or len(reps) < 3:
            return
        for key, adult in reps.items():
            register_representative(world, key, adult)
        for coverage, key, stock in sorted(candidates):
            if self.mode == "one" and key != FOCUS:
                continue
            h = human.households[key]
            parcel = human.land_parcels.get("parcel:" + h.home_node)
            if not parcel or parcel.owner_id != key or parcel.owner_type != "household":
                continue
            for option in sorted(options):
                hours, node, pid = option
                travel = roads.travel_tu(h.home_node, node)
                if travel > window:
                    continue
                # 搬运口粮按一整户一天计算，不以借贷补足。
                cost = ceil(need[key])
                if stock < cost:
                    continue
                voters = [a for k, a in reps.items() if k != key]
                decision = propose_council_decision(
                    world, "trial:" + key, subject=f"relocate:{key}:{pid}",
                    proposer_agent_id=voters[0], affected_household_ids=[key],
                )
                for voter in voters:
                    cast_council_vote(world, decision.decision_id, voter, True)
                    if decision.status != "voting":
                        break
                old = h.home_node
                relocate_household(world, household_id=key, new_parcel_id=pid,
                                   decision_id=decision.decision_id)
                balance = cost
                for field in fields:
                    amount = round(getattr(h, field) * 100)
                    used = min(balance, amount)
                    setattr(h, field, (amount - used) / 100)
                    balance -= used
                self.moves.append(dict(home=key, before=old, after=node, days=round(coverage, 2),
                                       cost=cost / 100, old_tu=fishing_time(old), new_tu=hours))
                options.remove(option)
                break

    def report(self, world):
        counts = Counter()
        catches = Counter()
        harvests = []
        movers = {move["home"] for move in self.moves}
        for tick, raw in world.event_log.conn.execute(
            "SELECT tick,payload FROM events WHERE event_type='agent_action_taken' AND tick>=?", (REVIEW,)
        ):
            p = json.loads(raw)
            if p["household_id"] == FOCUS:
                counts[p["action"]] += 1
                if p["action"] == "harvest":
                    harvests.append([tick, p["agent_name"], p["expected_yield"]])
            if p["action"] == "fish":
                group = "movers" if p["household_id"] in movers else "others"
                catches[group] += round(100 * (p["fish_after"] - p["fish_before"]))
                catches[p["household_id"]] += round(100 * (p["fish_after"] - p["fish_before"]))
        death_days = {e["payload"]["agent_id"]: e["tick"]
                      for e in world.event_log.by_type("agent_died")}
        people = world.state.human.agents
        return dict(mode=self.mode, vacancies=self.vacancies, applicants=self.applicants,
                    moves=self.moves, focus_actions=counts,
                    focus_harvests=harvests,
                    focus_death_days={k: death_days.get(k) for k in sorted(self.focus)},
                    focus_alive={k: people[k].alive for k in sorted(self.focus)},
                    fish_gains={k: v / 100 for k, v in sorted(catches.items())},
                    tracked=len(self.tracked),
                    tracked_alive=sum(people[k].alive for k in self.tracked))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["stay", "one", "all"])
    parser.add_argument("--seed", type=int, default=20261118)
    args = parser.parse_args()
    print(json.dumps(simulate(args.seed, 720, False, policy=MoveTrial(args.mode)), ensure_ascii=False))
