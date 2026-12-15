"""复现冬末签约组周家用水，每次只改变秋季备水天数。"""
import argparse
import json

from scripts.food_experiment import simulate
from scripts.winter_experiment import WinterTrial


class WaterProbe(WinterTrial):
    def __init__(self, reserve):
        super().__init__(True)
        self.reserve_days = reserve
        self.daily = {}
        self.decisions = []

    def __call__(self, world, homes, need):
        if not self.installed:
            tuning = world.config.agents.tuning
            if self.reserve_days is not None:
                tuning.water.seasonal_reserve_days["autumn"] = self.reserve_days
            super().__call__(world, homes, need)
            decide = self.module._decide

            def trace(p, tuning, tu_remaining=None, preferred_action=None):
                action = decide(p, tuning, tu_remaining, preferred_action)
                if world.current_tick >= 330 and p.agent.household_id == "hh_home_wealthy_04":
                    self.decisions.append([
                        world.current_tick, p.agent.agent_id, p.agent.hunger, p.agent.health,
                        p.can_eat, p.household_water, tu_remaining,
                        self.module._tu_total("collect_water", p, tuning), action,
                    ])
                return action

            self.module._decide = trace
        else:
            super().__call__(world, homes, need)
        home = self.homes.get("hh_home_wealthy_04")
        if home and world.current_tick >= 270:
            self.daily[world.current_tick] = [self.food(home) / 100, home.water]

    def report(self, world):
        family = {row[1] for row in self.decisions}
        people = world.state.human.agents
        return dict(reserve=self.reserve_days, daily=self.daily, decisions=self.decisions,
                    members={k: [people[k].name, people[k].birth_tick, people[k].alive]
                             for k in sorted(family)},
                    incapacitated=[[e["tick"], e["payload"]["agent_id"]]
                                   for e in world.event_log.by_type("agent_incapacitated")
                                   if e["payload"]["agent_id"] in family])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reserve", type=int)
    args = parser.parse_args()
    print(json.dumps(simulate(20261118, 405, False, policy=WaterProbe(args.reserve)), ensure_ascii=False))
