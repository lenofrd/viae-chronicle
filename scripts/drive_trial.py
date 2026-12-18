"""Matched one-decision experiments in effort preference and available time."""
import argparse
import json
from pathlib import Path
from unittest.mock import patch
from scripts.joint_audit import run
from vale.domains.society.agents.decision import DecisionMixin
from vale.domains.society.agents.perception import drive


def trial(output, seed, days, spread):
    score, choose = DecisionMixin._score, DecisionMixin._decide
    switches = []
    neutral = False

    def varied(self, job, p, tuning, weights, urgency):
        if not neutral:
            factor = 1 + spread * drive(seed, p.agent.agent_id)
            weights = dict(weights, economy=weights["economy"]*factor)
        return score(self, job, p, tuning, weights, urgency)

    def traced(self, p, tuning, tu_remaining=None, preferred_action=None):
        nonlocal neutral
        actual = choose(self, p, tuning, tu_remaining, preferred_action)
        neutral = True
        try:
            other = choose(self, p, tuning, tu_remaining, preferred_action)
        finally:
            neutral = False
        if actual != other:
            shorter = choose(self, p, tuning, max(0,tu_remaining-1),preferred_action)
            switches.append(dict(person=p.agent.agent_id, drive=drive(seed,p.agent.agent_id),
                                 time=tu_remaining, task=preferred_action, actual=actual,
                                 neutral=other, less_time=shorter))
        return actual

    with patch.object(DecisionMixin,"_score",varied), patch.object(DecisionMixin,"_decide",traced):
        run(output,seed,days)
    (output/"preferences.json").write_text(json.dumps(switches),encoding="utf8")


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    parser.add_argument("--seed",type=int,default=20261121)
    parser.add_argument("--days",type=int,default=60)
    parser.add_argument("--spread",type=float,default=0.2)
    trial(**vars(parser.parse_args()))
