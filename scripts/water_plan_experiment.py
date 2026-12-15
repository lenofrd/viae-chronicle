"""隔离对照：家庭按实际用餐频率、井距和可能新增人口规划冬季用水。"""
import argparse
from collections import Counter, defaultdict, deque
import json

from scripts.food_experiment import simulate
from scripts.winter_experiment import WinterTrial
from vale.core.calendar import DAYS_PER_YEAR
from vale.domains.society.agents.demographics import age_years
from vale.domains.society.households import household_members


SEASON = DAYS_PER_YEAR // 4
FOCUS = "hh_home_wealthy_04"


def daily_rate(history, water, meals):
    """以人日为分母。已经断餐时不把受限消费当作真实需求。"""
    people = sum(n for n, _ in history)
    observed = sum(count for _, count in history) / people if people else 0
    return water.daily_consumption_per_member + water.water_per_meal * max(meals, observed)


def forecast(day, stock, rate, count, births):
    """返回入冬前应存总量及按现有库存、无补给时首个无法满足全天需求的日期。"""
    spring = ((day - 1) // DAYS_PER_YEAR + 1) * DAYS_PER_YEAR + 1
    winter = spring - SEASON
    # 多留开春第一天的用水，避免当天轮到取水人之前无法做饭。
    target = rate * (count * (SEASON + 1) + sum(max(0, spring + 1 - max(winter, b)) for b in births))
    remaining = stock
    for tick in range(day, spring + 1):
        remaining -= rate * (count + sum(b <= tick for b in births))
        if remaining < -1e-9:
            return target, tick
    return target, None


class WaterTrial(WinterTrial):
    def __init__(self, mode):
        super().__init__(True)
        self.water_mode = mode
        self.history = defaultdict(lambda: deque(maxlen=28))
        self.records = {}
        self.targets = {}
        self.water_metrics = Counter()
        self.children = {}
        self.meals = Counter()
        self.members = {}

    def __call__(self, world, homes, need):
        first = not self.installed
        super().__call__(world, homes, need)
        tuning = world.config.agents.tuning
        if first:
            self.previous = self.module._water_reserve_target
            self.module._water_reserve_target = self.target
        day = world.current_tick
        phase = (day - 1) % DAYS_PER_YEAR
        self.targets.clear()
        for key, n in self.members.items():
            self.history[key].append((n, self.meals[key]))
        self.members.clear()
        self.meals.clear()
        for h in homes:
            key = h.household_id
            members = [a for a in household_members(world, h) if a.alive]
            self.members[key] = len(members)
            if day == 2 * SEASON + 1:
                self.children.update({a.agent_id: key for a in members
                                      if age_years(a.birth_tick, day) < tuning.dependency.max_age})
            if phase >= 3 * SEASON:
                self.water_metrics["winter_home_days"] += 1
                if self.food(h) and h.water < tuning.water.water_per_meal:
                    self.water_metrics["food_without_water"] += 1
            if 2 * SEASON <= phase < 3 * SEASON:
                self.plan(world, h, members, tuning)

    def plan(self, world, home, members, tuning):
        key = home.household_id
        day = world.current_tick
        water = tuning.water
        times = world.config.natural_params.climate_evolution.seasons
        trip = 2 * self.module._spatial.travel_tu(home.home_node, "well") + tuning.action.tu_cost["collect_water"]
        if trip <= times["winter"].work_window_tu + 1e-9:
            return
        rate = daily_rate(self.history[key], water, tuning.physiology.daily_meals_per_member)
        births = []
        for a in members:
            if a.sex.value != "female" or not a.spouse_id or a.incapacitated:
                continue
            spouse = world.state.human.agents.get(a.spouse_id)
            if not spouse or not spouse.alive or spouse.incapacitated or spouse.household_id != key:
                continue
            earliest = max(day, a.last_birth_tick + tuning.birth.interval_days
                           if a.last_birth_tick is not None else day)
            if (tuning.birth.min_age_female <= age_years(a.birth_tick, earliest) <= tuning.birth.max_age_female
                    and age_years(spouse.birth_tick, earliest) <= tuning.birth.max_age_male
                    and min(a.health, spouse.health) >= tuning.birth.min_health):
                births.append(earliest)
        total, dry = forecast(day, home.water, rate, len(members), births)
        progress = ((day - 1) % SEASON + 1) / SEASON
        self.targets[key] = max(water.household_stock_target, total * progress)
        if day % SEASON == 0:
            self.records.setdefault(day, {})[key] = dict(
                members=len(members), rate=round(rate, 4), trip=round(trip, 3),
                possible_births=births, target=round(total, 2), water=home.water, first_shortage=dry)

    def target(self, p, tuning):
        key = p.agent.household_id
        if key in self.targets:
            if self.water_mode == "plan":
                return self.targets[key]
            if self.water_mode == "fixed":
                return max(tuning.water.household_stock_target,
                           p.household_daily_water_need * 110 * p.season_progress)
        return self.previous(p, tuning)

    def perform(self, world, agent, action, p, tuning, **kwargs):
        super().perform(world, agent, action, p, tuning, **kwargs)
        if action == "eat":
            self.meals[agent.household_id] += 1
        if action == "farm":
            self.water_metrics["farm_millitu"] += round(kwargs["tu_spent"] * 1000)
        if p.season.value == "autumn" and action in ("collect_water", "harvest"):
            if action == "collect_water":
                self.water_metrics[action] += 1
            self.water_metrics[action + "_millitu"] += round(kwargs["tu_spent"] * 1000)

    def report(self, world):
        report = super().report(world)
        deaths = {e["payload"]["agent_id"]: [e["tick"], e["payload"]["cause"]]
                  for e in world.event_log.by_type("agent_died")}
        blocked = set()
        tuning = world.config.agents.tuning
        phys = tuning.physiology
        for t, raw in world.event_log.conn.execute(
            "SELECT tick,payload FROM events WHERE event_type='agent_action_taken'"
        ):
            p = json.loads(raw)
            if ((t - 1) % DAYS_PER_YEAR >= 3 * SEASON and p["action"] == "rest"
                    and p["hunger_before"] + phys.hunger_gain_per_tick >= phys.hunger_health_damage_threshold
                    and p["water_before"] < tuning.water.water_per_meal
                    and any(p[f + "_before"] > 0 for f in self.fields_food)):
                blocked.add((t, p["agent_id"]))
        self.water_metrics["hungry_rest_days"] = len(blocked)
        return dict(mode=self.water_mode, labor_mode=self.mode,
                    metrics=self.water_metrics, yearly=report["yearly"],
                    children={k: deaths.get(k) for k in self.children},
                    focus_children=[k for k, h in self.children.items() if h == FOCUS],
                    forecasts=self.records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["base", "fixed", "plan"])
    parser.add_argument("--seed", type=int, default=20261118)
    args = parser.parse_args()
    print(json.dumps(simulate(args.seed, 720, False, policy=WaterTrial(args.mode)), ensure_ascii=False))
