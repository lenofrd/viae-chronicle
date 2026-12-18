"""Compare the person projection with live state after every simulated day."""
import json
import sys

from scripts.food_experiment import town
from vale.core.event_log import EventLog
from vale.core.replay import ReplayEngine
from vale.core.scheduler import run_tick
from vale.domains.society.projection import SocietyProjection
from vale.world.assembly import build_world, full_modules


def check(seed, days):
    cfg = town(seed)
    log = EventLog()
    world = build_world(cfg, log, modules=full_modules(seed, cfg))
    replay = ReplayEngine(cfg, cfg.world.start_tick)
    replay.register(SocietyProjection())
    checks, counts, examples = 0, {}, {}
    try:
        for _ in range(days):
            day = world.current_tick
            with log.batch():
                run_tick(world)
            events = log.between_ticks(day - 1, day)
            if any(e["event_type"] in ("agent_error", "module_error") for e in events):
                raise ValueError(day)
            people = replay.replay(events).state.human.agents
            if set(people) != set(world.state.human.agents):
                raise ValueError((day, set(people) ^ set(world.state.human.agents), counts, examples))
            for uid, actor in world.state.human.agents.items():
                for field in ("health", "alive", "incapacitated", "illness_days_left",
                              "life_stage", "death_cause", "last_injury_tick"):
                    checks += 1
                    actual, projected = getattr(actor, field), getattr(people[uid], field)
                    if field == "health" and abs(actual - projected) <= 0.005001:
                        continue
                    if actual != projected:
                        counts[field] = counts.get(field, 0) + 1
                        examples.setdefault(field, [day, uid, actual, projected])
        return dict(seed=seed, days=days, checks=checks, counts=counts, examples=examples)
    finally:
        log.close()


if __name__ == "__main__":
    result = check(int(sys.argv[1]), int(sys.argv[2]))
    print(json.dumps(result))
    sys.exit(bool(result["counts"]))
