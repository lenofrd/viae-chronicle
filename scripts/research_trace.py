"""Collect full-population evidence without consulting previous results."""
import hashlib
import json
from time import perf_counter

from scripts.food_experiment import redistribute, simulate
from scripts.labor_experiment import LaborTrial
from scripts.move_experiment import MoveTrial
from scripts.wage_experiment import WageTrial
from scripts.water_plan_experiment import WaterTrial
from scripts.winter_experiment import WinterTrial
from vale.domains.society.agents import AgentModule
from vale.domains.society.agents.demographics import age_years


SCENARIOS = {
    "standard": (None, None),
    "food-share": (None, None),
    **{f"labor-{m}": (LaborTrial, m) for m in ("stay", "reap", "cooperate")},
    **{f"move-{m}": (MoveTrial, m) for m in ("stay", "one", "all")},
    **{f"wage-{m}": (WageTrial, m) for m in ("share", "daily", "advance")},
    "winter-base": (WinterTrial, False),
    "winter-early": (WinterTrial, True),
    "water-base": (WaterTrial, "base"),
    "water-fixed": (WaterTrial, "fixed"),
    "plan": (WaterTrial, "plan"),
}


def details(seed, days, scenario):
    factory, mode = SCENARIOS[scenario]
    policy = factory(mode) if factory else None
    return simulate(seed, days, scenario == "food-share", policy=policy)


class Observer:
    def __init__(self, scenario, targets, *, relief=None, audit=None):
        self.audit = audit
        self.relief = relief
        self.transfers = []
        self.discounts = {}
        self.supply = {}
        factory, self.mode = SCENARIOS[scenario]
        self.policy = factory(self.mode) if factory else None
        self.targets = set(targets)
        self.rows = []
        self.changes = 0
        self.module = None

    def __call__(self, world, homes, need):
        fields = world.config.agents.tuning.physiology.food_fields
        day = world.current_tick
        stock = {h.household_id: sum(round(getattr(h, f) * 100) for f in fields) for h in homes}
        self.supply[day] = [sum(stock.values()), sum(need.values()),
                            sum(v == 0 for v in stock.values()),
                            sum(v > 45 * need[k] for k, v in stock.items())]
        if self.relief and self.relief["mode"] != "travel" and day >= self.relief["start"] and homes:
            if self.relief["mode"] == "share":
                amount = redistribute(homes, need, fields)
                if sum(stock.values()) != sum(round(getattr(h, f) * 100) for h in homes for f in fields):
                    raise ValueError("redistribution lost food")
            elif self.relief["mode"] == "supply":
                amount = 0
                for h in homes:
                    if h.household_id in self.relief["homes"] and not stock[h.household_id]:
                        units = len(h.member_ids) * world.config.agents.tuning.physiology.eat_grain_cost
                        h.grain = units
                        amount += round(units * 100)
            else:
                raise ValueError("unknown intervention")
            if amount:
                self.transfers.append([day, amount])
        if self.policy:
            self.policy(world, homes, need)
            if isinstance(self.policy, WaterTrial) and (
                self.policy.mode, self.policy.payment, self.policy.early, self.policy.water_mode
            ) != ("cooperate", "advance", True, self.mode):
                raise RuntimeError("scenario drift")
        if self.module is None:
            self.module = next(m for m in world.modules if isinstance(m, AgentModule))
            self.original = self.module._recover_health
            self.module._recover_health = self.observe
            if self.relief and self.relief["mode"] == "travel":
                original_cost = self.module._tu_total

                def cost(action, perception, tuning):
                    normal = original_cost(action, perception, tuning)
                    key = perception.agent.agent_id
                    if action == "eat" and self.relief["dates"].get(key) == world.current_tick:
                        travel = perception.travel_cost(perception.home_node)
                        if travel > 0:
                            self.discounts[key] = [world.current_tick, normal, normal - travel]
                            return normal - travel
                    return normal

                self.module._tu_total = cost

    def observe(self, world, a, tuning):
        tick = world.current_tick
        cap = self.module._stamina_cap(a, tuning)
        h = tuning.health
        gate = self.module._recovery_gate(a, tuning)
        before = a.health
        ceiling = self.module._health_cap(age_years(a.birth_tick, tick), tuning)
        if a.agent_id in self.targets and cap <= gate and before < ceiling:
            gate = cap * gate / 100
            h = h.model_copy(update={"health_recovery_stamina_threshold": gate})
            tuning = tuning.model_copy(update={"health": h})
            self.changes += 1
        self.original(world, a, tuning)
        if before < ceiling:
            self.rows.append([tick, a.agent_id, a.life_stage, before, ceiling, a.hunger,
                              h.health_recovery_hunger_threshold, a.stamina, cap, gate, a.health])

    def report(self, world):
        if self.audit is not None and isinstance(self.policy, LaborTrial):
            from vale.domains.society.agents.production import _node_crop_type
            self.audit.contracts = getattr(self.policy, "contracts", [])
            self.audit.distributions = [
                [day, _node_crop_type(world, node), owner, gross, shares]
                for day, node, owner, gross, shares in self.policy.payouts
            ]
        conn = world.event_log.conn
        digest = hashlib.sha256()
        events = []
        actions, prefixes, violations = [], {}, []
        tuning = world.config.agents.tuning
        fields = tuning.physiology.food_fields
        count = size = 0
        for day, kind, raw in conn.execute("SELECT tick,event_type,payload FROM events ORDER BY id"):
            record = f"{day}\t{kind}\t{raw}\n".encode()
            if day not in prefixes:
                prefixes[day] = digest.hexdigest()
            p = json.loads(raw) if kind == "agent_action_taken" else None
            if self.audit is not None:
                self.audit.record(day, kind, raw, p)
            if p is not None:
                before, after = [round(sum(p[f + suffix] for f in fields), 2)
                                 for suffix in ("_before", "_after")]
                actions.append([day, p["agent_id"], p["household_id"], p["action"],
                                p["hunger_before"], p["hunger_after"], before, after,
                                p["water_before"], p["water_after"]])
                if p["action"] == "eat" and p["hunger_after"] < p["hunger_before"] and after >= before:
                    violations.append([day, p["agent_id"], before, after])
            digest.update(record)
            count += 1
            size += len(record)
            if kind in ("agent_died", "cold_exposure", "agent_incapacitated", "health_recovered"):
                events.append([day, kind, json.loads(raw)])
        return dict(actions=actions, prefixes={str(k): v for k, v in prefixes.items()},
                    supply={str(k): v for k, v in self.supply.items()}, free_meals=violations,
                    hunger_limit=tuning.physiology.hunger_health_damage_threshold,
                    meal_water=tuning.water.water_per_meal, relief=self.relief, transfers=self.transfers,
                    discounts=self.discounts, events=events, checks=self.rows, changes=self.changes, event_count=count,
                    stream_bytes=size, digest=digest.hexdigest())


def collect(seed, days, scenario, targets=(), *, relief=None, audit=None):
    start = perf_counter()
    result = simulate(seed, days, scenario == "food-share",
                      policy=Observer(scenario, targets, relief=relief, audit=audit), audit=audit)
    return dict(seed=seed, days=days, scenario=scenario, targets=sorted(targets),
                seconds=round(perf_counter()-start, 2), stats=result["stats"], **result["experiment"])
