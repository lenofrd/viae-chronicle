"""Within-decision fishing experience ablation. Only the fisher sees their catches."""
from collections import defaultdict
from contextlib import contextmanager
import gzip
import json
from math import isfinite
from unittest.mock import patch

from dataclasses import replace
from vale.domains.society.agents.decision import DecisionMixin


@contextmanager
def experiment(output, half_life):
    if output.exists():
        raise FileExistsError(output)
    if half_life <= 0:
        raise ValueError("positive half-life required")
    slots = defaultdict(int)
    perceive, decide = DecisionMixin._perceive, DecisionMixin._decide
    trace = None
    preferences = {}

    def observe(self, world, agent):
        view = perceive(self, world, agent)
        view.observation_day = world.current_tick
        return view

    def choose(self, p, tuning, tu_remaining=None, preferred_action=None):
        nonlocal trace
        key = p.observation_day, p.agent.agent_id
        slots[key] += 1
        chosen = decide(self, p, tuning, tu_remaining, preferred_action)
        if p.economy_factor != 1 and key[1] not in preferences and chosen is not None:
            common = replace(p, economy_factor=1.0)
            usual = decide(self, common, tuning, tu_remaining, preferred_action)
            if chosen != usual:
                shorter = max(0, tu_remaining - 1)
                candidates = {}
                for job in self._candidate_actions_for(p.agent, tuning):
                    score = self.score_action(job, p, tuning)
                    if not isfinite(score):
                        candidates[job] = "infeasible"
                        continue
                    candidates[job] = dict(score=score, common=self.score_action(job, common, tuning),
                                           time=self._tu_total(job, p, tuning))
                preferences[key[1]] = dict(day=key[0], slot=slots[key], factor=p.economy_factor,
                    task=preferred_action, bonus=tuning.utility.household_task_priority_bonus,
                    time=tu_remaining, chosen=chosen, neutral=usual, options=candidates,
                    less_time=decide(self,p,tuning,shorter,preferred_action))
        if "fish" not in p.expected_return_ratio:
            return chosen
        ratios = p.expected_return_ratio.copy()
        ratio = ratios.pop("fish")
        neutral = replace(p, expected_return_ratio=ratios)
        default = decide(self, neutral, tuning, tu_remaining, preferred_action)
        if chosen != default:
            options = {}
            for job in self._candidate_actions_for(p.agent, tuning):
                value = self.score_action(job, p, tuning)
                if not isfinite(value):
                    options[job] = "infeasible"
                    continue
                cost = self._tu_total(job, p, tuning)
                options[job] = dict(score=value, time=cost, fits=tu_remaining is None or cost <= tu_remaining+1e-9)
            cfg = tuning.gathering.actions["fish"]
            if trace is None:
                trace = gzip.open(output / "switches.json.gz", "xt", encoding="utf8", compresslevel=3)
                trace.write("[")
            else:
                trace.write(",")
            json.dump(dict(day=p.observation_day, person=p.agent.agent_id, samples=tuple(p.agent.gather_history["fish"]),
                              slot=slots[key], bonus=tuning.utility.household_task_priority_bonus,
                              prior_score=self.score_action("fish", neutral, tuning), portion=cfg.output_amount,
                              prior=cfg.base_success_rate, ratio=ratio, time=tu_remaining, task=preferred_action,
                              without=default, chosen=chosen, options=options), trace, allow_nan=False)
        return chosen

    with (patch.object(DecisionMixin, "_perceive", observe), patch.object(DecisionMixin, "_decide", choose)):
        try:
            yield
        finally:
            if preferences:
                with (output / "preferences.json").open("x", encoding="utf8") as f:
                    json.dump(preferences, f, allow_nan=False)
            if trace is not None:
                trace.write("]")
                trace.close()
            elif output.exists() and not (output / "switches.json.gz").exists():
                with gzip.open(output / "switches.json.gz", "xt", encoding="utf8") as stream:
                    stream.write("[]")
