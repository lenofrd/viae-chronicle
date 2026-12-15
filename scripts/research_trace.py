"""Collect full-population evidence without consulting previous results."""
import hashlib
import json
from time import perf_counter

from scripts.food_experiment import simulate
from vale.domains.society.agents import AgentModule
from vale.domains.society.agents.demographics import age_years


class Observer:
    def __init__(self, scenario, targets):
        self.policy = None
        if scenario == "plan":
            from scripts.water_plan_experiment import WaterTrial
            self.policy = WaterTrial("plan")
        elif scenario != "standard":
            raise ValueError(scenario)
        self.targets = set(targets)
        self.rows = []
        self.changes = 0
        self.module = None

    def __call__(self, world, homes, need):
        if self.policy:
            self.policy(world, homes, need)
            if (self.policy.mode, self.policy.water_mode) != ("cooperate", "plan"):
                raise RuntimeError("scenario drift")
        if self.module is None:
            self.module = next(m for m in world.modules if isinstance(m, AgentModule))
            self.original = self.module._recover_health
            self.module._recover_health = self.observe

    def observe(self, world, a, tuning):
        tick = world.current_tick
        cap = self.module._stamina_cap(a, tuning)
        h = tuning.health
        gate = h.health_recovery_stamina_threshold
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
        conn = world.event_log.conn
        digest = hashlib.sha256()
        events = []
        count = size = 0
        for day, kind, raw in conn.execute("SELECT tick,event_type,payload FROM events ORDER BY id"):
            record = f"{day}\t{kind}\t{raw}\n".encode()
            digest.update(record)
            count += 1
            size += len(record)
            if kind in ("agent_died", "cold_exposure", "agent_incapacitated", "health_recovered"):
                events.append([day, kind, json.loads(raw)])
        return dict(events=events, checks=self.rows, changes=self.changes, event_count=count,
                    stream_bytes=size, digest=digest.hexdigest())


def collect(seed, days, scenario, targets=()):
    start = perf_counter()
    result = simulate(seed, days, False, policy=Observer(scenario, targets))
    return dict(seed=seed, days=days, scenario=scenario, targets=sorted(targets),
                seconds=round(perf_counter()-start, 2), stats=result["stats"], **result["experiment"])
