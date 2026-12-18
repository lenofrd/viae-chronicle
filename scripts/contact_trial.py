"""Single change: restrict matching of household food loans to known contacts."""
import argparse
from contextlib import ExitStack
from functools import wraps
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.joint_audit import run
from vale.domains.society import social
from vale.domains.society.agents import actions, decision, perception


def local(selector):
    @wraps(selector)
    def choose(world, debtor_household_id, *args, **kwargs):
        human = world.state.human
        visible = {}
        ttl = world.config.agents.tuning.social.acquaintance_ttl
        for uid in human.households[debtor_household_id].member_ids:
            actor = human.agents[uid]
            if not actor.alive:
                continue
            for other in actor.acquaintances:
                peer = human.agents.get(other)
                if not peer or not peer.alive or peer.household_id in visible:
                    continue
                if social.get_social_view(world.state, uid, other, world.current_tick, ttl)["known"]:
                    visible[peer.household_id] = human.households[peer.household_id]
        view = SimpleNamespace(agents=human.agents, households=visible)
        return selector(SimpleNamespace(state=SimpleNamespace(human=view)), debtor_household_id, *args, **kwargs)
    return choose


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--days", type=int, default=720)
    parser.add_argument("--seed", type=int, default=20261121)
    args = parser.parse_args()
    with ExitStack() as stack:
        for name in ("select_creditor", "select_food_creditor"):
            restricted = local(getattr(perception, name))
            for module in (actions, decision, perception):
                stack.enter_context(patch.object(module, name, restricted))
        run(args.output, args.seed, args.days)
