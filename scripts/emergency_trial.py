"""Sensitivity to emergency meals taking precedence over building a water reserve."""
import argparse
from pathlib import Path
from unittest.mock import patch

from scripts.joint_audit import run
from vale.domains.society.agents.decision import DecisionMixin

choose = DecisionMixin._decide


def emergency(self, p, tuning, tu_remaining=None, preferred_action=None):
    action = choose(self, p, tuning, tu_remaining, preferred_action)
    phys = tuning.physiology
    actor = p.agent
    if (action == "collect_water" and p.can_eat
            and actor.hunger + phys.hunger_gain_per_tick > phys.hunger_health_damage_threshold
            and actor.health <= phys.hunger_health_damage
            and p.household_water >= tuning.water.water_per_meal
            and (tu_remaining is None or self._tu_total("eat", p, tuning) <= tu_remaining + 1e-9)):
        return "eat"
    return action


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, default=20261121)
    parser.add_argument("--days", type=int, default=720)
    args = parser.parse_args()
    with patch.object(DecisionMixin, "_decide", emergency):
        run(args.output, args.seed, args.days)
