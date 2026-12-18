"""Counterfactual only. Keep stamina costs and routes but remove the market time gate."""
from unittest.mock import patch

from scripts.research import main
from vale.domains.society.agents.market import MarketMixin


class UnlimitedTime:
    def get(self, member, default):
        return float("inf")


def run():
    choose = MarketMixin._market_executor

    def unconstrained(self, *args, **kwargs):
        with patch.object(self, "_available_tu", UnlimitedTime()):
            return choose(self, *args, **kwargs)

    with patch.object(MarketMixin, "_market_executor", unconstrained):
        main()


if __name__ == "__main__":
    run()
