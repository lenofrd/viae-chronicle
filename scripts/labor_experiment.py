"""隔离实验：秋收帮工与春夏协作。只生成统计，不向正式世界写入。"""
import argparse
from collections import Counter, defaultdict
import json

from scripts.food_experiment import simulate
from vale.contracts.queries import EnvironmentQuery, SpatialQuery
from vale.core.calendar import DAYS_PER_YEAR
from vale.domains.society.agents import AgentModule
from vale.domains.society.agents.constants import IMPOSSIBLE
from vale.domains.society.agents.production import _node_crop_type
from vale.domains.society.households import work_node_of


def split_crop(cents, labor, reaper):
    """收割户得两成，其余按有效耕作次数分配，余分按最大余数法处理。"""
    if not labor:
        return {reaper: cents}
    pool = cents * 4 // 5
    total = sum(labor.values())
    result = {key: pool * n // total for key, n in labor.items()}
    order = sorted(labor, key=lambda k: (-(pool * labor[k] % total), k))
    for key in order[:pool - sum(result.values())]:
        result[key] += 1
    result[reaper] = result.get(reaper, 0) + cents - pool
    return result


class LaborTrial:
    def __init__(self, mode):
        self.mode = mode
        self.labor = defaultdict(Counter)
        self.shared = set()
        self.metrics = Counter()
        self.payouts = []
        self.active = set()
        self.installed = False

    def __call__(self, world, homes, need):
        self.active = {h.household_id for h in homes}
        if self.installed:
            return
        self.installed = True
        module = next(m for m in world.modules if isinstance(m, AgentModule))
        self.module = module
        self.execute = module._execute
        self.repay = module._repay_debts
        module._execute = self.dispatch
        module._repay_debts = self.settle
        self.fields = sorted(SpatialQuery.field_ids(world))

    def dispatch(self, world, agent, action, p, tuning, **kwargs):
        if kwargs.get("idle") and self.mode != "stay":
            if self.offer(world, agent, p, tuning, kwargs):
                return
        self.perform(world, agent, action, p, tuning, **kwargs)

    def perform(self, world, agent, action, p, tuning, **kwargs):
        node = work_node_of(world, agent)
        if action == "harvest" and node in self.shared:
            h = world.state.human.households[agent.household_id]
            self.before = round(getattr(h, _node_crop_type(world, node)) * 100)
        self.execute(world, agent, action, p, tuning, **kwargs)
        if action == "farm":
            self.labor[node][agent.household_id] += 1
        elif action == "harvest":
            self.labor.pop(node, None)
            self.shared.discard(node)

    def offer(self, world, agent, p, tuning, slot):
        # 留足首月给原使用户，之后才开放集体田。每天至多接一单。
        season = p.season.value
        if (world.current_tick - 1) % (DAYS_PER_YEAR // 4) < 30:
            return False
        if season == "autumn":
            job = "harvest"
        elif self.mode == "cooperate" and season in ("spring", "summer"):
            job = "farm"
        else:
            return False
        budget = slot["tu_spent"]
        if budget < tuning.action.tu_cost[job] or agent.stamina <= 0:
            return False
        stage = tuning.aging.stage_by_name(agent.life_stage)
        if not stage or not stage.work_allowed:
            return False
        candidates = []
        for node in self.fields:
            parcel = world.state.human.land_parcels.get("parcel:" + node)
            if not parcel or parcel.owner_type != "collective" or parcel.contested or parcel.attributes.get("restricted"):
                continue
            growth = EnvironmentQuery.field_growth(world, node)
            if (growth >= tuning.agriculture.harvest_growth_threshold) != (job == "harvest"):
                continue
            record = world.state.human.field_season_labor.get(node, {})
            if (job == "farm" and record.get("year") == EnvironmentQuery.year(world)
                    and record.get("season") == season
                    and record["labor_completed"] >= tuning.agriculture.field_labor_required_by_season[season]):
                continue
            distance = self.module._spatial.travel_tu(agent.location, node)
            if distance * 2 + tuning.action.tu_cost[job] <= budget + 1e-9:
                candidates.append((-growth, distance, node))
        original = agent.work_node
        try:
            for _, _, node in sorted(candidates):
                agent.work_node = node
                view = self.module._perceive(world, agent)
                cost = self.module._tu_total(job, view, tuning)
                if cost > budget + 1e-9 or self.module.score_action(job, view, tuning) == IMPOSSIBLE:
                    continue
                self.shared.add(node)
                self.do_job(world, agent, job, view, tuning, slot=slot["slot"],
                            tu_spent=cost, tu_remaining=max(0, budget - cost))
                self.metrics[job] += 1
                self.metrics["time_milli"] += round(cost * 1000)
                return True
        finally:
            agent.work_node = original
        return False

    def do_job(self, *args, **kwargs):
        self.perform(*args, **kwargs)

    def distribute(self, node, gross, labor, key):
        return split_crop(gross, labor, key)

    def settle(self, world, agent, tuning, *, source, max_repay):
        # 生产逻辑刚将毛收成入账，在偿债前分配本次增量。
        node = work_node_of(world, agent)
        if source == "harvest" and node in self.shared:
            human = world.state.human
            key = agent.household_id
            home = human.households[key]
            crop = _node_crop_type(world, node)
            gross = round(getattr(home, crop) * 100) - self.before
            labor = {k: n for k, n in self.labor[node].items() if k in self.active}
            shares = self.distribute(node, gross, labor, key)
            if gross < 0 or sum(shares.values()) != gross:
                raise ValueError("invalid crop settlement")
            setattr(home, crop, self.before / 100)
            for hid, amount in shares.items():
                recipient = human.households[hid]
                setattr(recipient, crop, (round(getattr(recipient, crop) * 100) + amount) / 100)
            self.payouts.append([world.current_tick, node, key, gross, shares])
        self.repay(world, agent, tuning, source=source, max_repay=max_repay)

    def report(self, world):
        yearly = [Counter(), Counter()]
        for tick, raw in world.event_log.conn.execute(
            "SELECT tick,payload FROM events WHERE event_type='agent_action_taken' ORDER BY id"
        ):
            p = json.loads(raw)
            y = yearly[(tick - 1) // DAYS_PER_YEAR]
            if p["action"] == "harvest":
                y["harvest"] += 1
                y[p["crop"]] += p["expected_yield"]
            if p["action"] == "fish":
                y["fish"] += round(p["fish_after"] - p["fish_before"], 2)
        return dict(mode=self.mode, jobs=self.metrics, yearly=yearly, payouts_cents=self.payouts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["stay", "reap", "cooperate"])
    parser.add_argument("--seed", type=int, default=20261118)
    args = parser.parse_args()
    print(json.dumps(simulate(args.seed, 720, False, policy=LaborTrial(args.mode)), ensure_ascii=False))
