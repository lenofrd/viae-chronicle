"""冬末预订春耕。对照组直到第一次劳动完成才支付，同组内保持原秋收分成规则。"""
import argparse
import json

from scripts.food_experiment import simulate
from scripts.wage_experiment import WageTrial
from vale.core.calendar import DAYS_PER_YEAR, DAYS_PER_MONTH
from vale.domains.society.agents.demographics import age_years
from vale.domains.society.households import household_members


SIGN = DAYS_PER_YEAR - DAYS_PER_MONTH + 1
FIRST_JOB = DAYS_PER_YEAR + DAYS_PER_MONTH + 1
AUTUMN = DAYS_PER_YEAR + DAYS_PER_YEAR // 2 + 1


class WinterTrial(WageTrial):
    def __init__(self, early):
        super().__init__("advance")
        self.early = early
        self.orders = {}
        self.cohort = {}
        self.first_empty = {}
        self.empty_days = {}
        self.rejected = {}

    def __call__(self, world, homes, need):
        super().__call__(world, homes, need)
        day = world.current_tick
        if not SIGN <= day < AUTUMN:
            return
        for key, home in self.homes.items():
            if not self.food(home):
                self.first_empty.setdefault(key, day)
                self.empty_days[key] = self.empty_days.get(key, 0) + 1
        if day != SIGN:
            return
        tuning = world.config.agents.tuning
        applicants = []
        for key, home in self.homes.items():
            members = [a for a in household_members(world, home) if a.alive]
            days = self.food(home) / need[key]
            self.cohort[key] = dict(
                days=round(days, 2),
                children=[a.agent_id for a in members
                          if age_years(a.birth_tick, day) < tuning.dependency.max_age],
            )
            if days >= FIRST_JOB - SIGN:
                continue
            if not any(not a.incapacitated and tuning.aging.stage_for(
                    age_years(a.birth_tick, day)).work_allowed for a in members):
                self.rejected[key] = "no_worker"
                continue
            applicants.append((days, key))
        if self.early:
            self.reserve(applicants)

    def reserve(self, applicants):
        for _, key in sorted(applicants):
            if key in self.pending:
                raise ValueError("unfinished prior contract")
            payer = self.fund(key, SIGN, 3, completed=0)
            if payer:
                self.orders[key] = dict(payer=payer, worked=[])
            else:
                self.rejected[key] = "no_funding"

    def contract(self, worker, day):
        order = self.orders.get(worker)
        if order and day < AUTUMN and len(order["worked"]) < 3:
            if day < FIRST_JOB or worker not in self.pending:
                raise ValueError("invalid winter job")
            order["worked"].append(day)
        return super().contract(worker, day)

    def report(self, world):
        result = super().report(world)
        deaths = {e["payload"]["agent_id"]: [e["tick"], e["payload"]["cause"]]
                  for e in world.event_log.by_type("agent_died")}
        children = {child: deaths.get(child) for h in self.cohort.values() for child in h["children"]}
        result.update(early=self.early, winter_orders=self.orders, rejected=self.rejected,
                      cohort=self.cohort, child_deaths=children, first_empty=self.first_empty,
                      empty_days=self.empty_days)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--early", action="store_true")
    parser.add_argument("--seed", type=int, default=20261118)
    args = parser.parse_args()
    print(json.dumps(simulate(args.seed, 720, False, policy=WinterTrial(args.early)), ensure_ascii=False))
