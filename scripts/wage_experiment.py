"""闲时补耕的三种结算方式。所有金额按百分之一粮记录，仅供内存实验使用。"""
import argparse
from collections import Counter, defaultdict
import json
from math import ceil

from scripts.food_experiment import simulate
from scripts.labor_experiment import LaborTrial, split_crop
from vale.core.calendar import DAYS_PER_YEAR
from vale.domains.society.households import work_node_of


WAGE = 200


class WageTrial(LaborTrial):
    def __init__(self, payment):
        super().__init__("cooperate")
        self.payment = payment
        self.pending = {}
        self.claims = defaultdict(Counter)
        self.paid = Counter()
        self.received = Counter()
        self.earned = Counter()
        self.unworked = Counter()
        self.contracts = []
        self.empty = Counter()
        self.expired = 0

    def __call__(self, world, homes, need):
        super().__call__(world, homes, need)
        self.homes = {h.household_id: h for h in homes}
        self.need = need
        self.fields_food = world.config.agents.tuning.physiology.food_fields
        for key, home in self.homes.items():
            if not self.food(home):
                self.empty[key] += 1
        # 秋季开始，未完成的预订由出资方承担，不能追索到下一季。
        if (world.current_tick - 1) % DAYS_PER_YEAR == DAYS_PER_YEAR // 2:
            for employer, left in self.pending.values():
                self.unworked[employer] += left * WAGE
            self.pending.clear()

    def food(self, home):
        return sum(round(getattr(home, f) * 100) for f in self.fields_food)

    def contract(self, worker, day):
        if self.payment == "share":
            return None
        if worker in self.pending:
            employer, left = self.pending.pop(worker)
            if left > 1:
                self.pending[worker] = (employer, left - 1)
            return employer
        home = self.homes[worker]
        stock = self.food(home)
        if stock >= 60 * self.need[worker]:
            return None
        units = 3 if self.payment == "advance" else 1
        return self.fund(worker, day, units, completed=1)

    def fund(self, worker, day, units, *, completed):
        home = self.homes[worker]
        stock = self.food(home)
        cost = WAGE * units
        offers = []
        for key, other in self.homes.items():
            if key == worker or round(other.grain * 100) < cost:
                continue
            spare = self.food(other) - ceil(90 * self.need[key])
            if spare >= cost:
                offers.append((-spare, key))
        if not offers:
            return None
        _, employer = min(offers)
        payer = self.homes[employer]
        payer.grain = (round(payer.grain * 100) - cost) / 100
        home.grain = (round(home.grain * 100) + cost) / 100
        self.paid[employer] += cost
        self.received[worker] += cost
        self.contracts.append([day, worker, employer, cost, stock, self.need[worker]])
        if units > completed:
            self.pending[worker] = (employer, units - completed)
        return employer

    def do_job(self, world, agent, job, view, tuning, **kwargs):
        super().do_job(world, agent, job, view, tuning, **kwargs)
        if job == "farm":
            worker = agent.household_id
            employer = self.contract(worker, world.current_tick)
            if employer:
                node = work_node_of(world, agent)
                self.claims[node][worker, employer] += 1

    def distribute(self, node, gross, labor, key):
        # 已付薪的劳动份额归出资户，不能再向工人重复发放。
        rights = self.labor[node].copy()
        funded = Counter()
        for (worker, employer), count in self.claims.pop(node, {}).items():
            if employer in self.active:
                rights[worker] -= count
                rights[employer] += count
                funded[employer] += count
            else:
                self.expired += count
        rights = {k: v for k, v in rights.items() if v and k in self.active}
        shares = split_crop(gross, rights, key)
        for employer, count in funded.items():
            crop = shares[employer] - (gross - gross * 4 // 5 if employer == key else 0)
            self.earned[employer] += round(crop * count / rights[employer])
        return shares

    def report(self, world):
        out = super().report(world)
        outstanding = sum(sum(c.values()) for c in self.claims.values())
        if sum(self.received.values()) != sum(self.paid.values()):
            raise ValueError("wage mismatch")
        out.update(payment=self.payment, contracts=self.contracts, paid=self.paid,
                   received=self.received, employer_crop=self.earned, unworked=self.unworked,
                   expired_jobs=self.expired, outstanding_jobs=outstanding, empty=self.empty)
        return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("payment", choices=["share", "daily", "advance"])
    parser.add_argument("--seed", type=int, default=20261118)
    args = parser.parse_args()
    print(json.dumps(simulate(args.seed, 720, False, policy=WageTrial(args.payment)), ensure_ascii=False))
