from collections import Counter
from types import SimpleNamespace

import pytest

from scripts.labor_experiment import LaborTrial, split_crop


def test_reaper_can_also_earn_a_labor_share():
    assert split_crop(15500, {"A": 30, "B": 10}, "B") == {"A": 9300, "B": 6200}
    assert split_crop(15500, {}, "B") == {"B": 15500}


@pytest.mark.parametrize("gross", [0, 1, 37, 12401, 15500])
def test_split_conserves_crop_and_is_independent_of_insert_order(gross):
    shares = split_crop(gross, {"B": 1, "A": 1, "C": 1}, "D")
    assert sum(shares.values()) == gross
    assert shares == split_crop(gross, {"A": 1, "C": 1, "B": 1}, "D")
    assert shares["A"] >= shares["B"] >= shares["C"]


def test_settlement_splits_only_new_crop_before_debt_collection():
    trial = LaborTrial("cooperate")
    trial.shared.add("field")
    trial.labor["field"] = Counter(A=2, dissolved=2)
    trial.active = {"A", "B"}
    trial.before = 450
    homes = {"A": SimpleNamespace(grain=3.5), "B": SimpleNamespace(grain=159.5)}
    world = SimpleNamespace(
        current_tick=212,
        state=SimpleNamespace(human=SimpleNamespace(households=homes)),
        config=SimpleNamespace(spatial=SimpleNamespace(nodes=[])),
    )
    agent = SimpleNamespace(household_id="B", work_node="field")
    observed = []
    trial.repay = lambda *a, **kw: observed.append(homes["B"].grain)
    trial.settle(world, agent, None, source="harvest", max_repay=10)
    assert observed == [35.5]
    assert homes["A"].grain == 127.5
    assert trial.payouts == [[212, "field", "B", 15500, {"A": 12400, "B": 3100}]]


def test_only_idle_slots_can_be_replaced():
    trial = LaborTrial("cooperate")
    observed = []
    trial.offer = lambda *args: observed.append("offer") or True
    trial.perform = lambda *args, **kwargs: observed.append(args[2])
    trial.dispatch(None, None, "eat", None, None)
    trial.dispatch(None, None, "rest", None, None, idle=False)
    trial.dispatch(None, None, "rest", None, None, idle=True)
    assert observed == ["eat", "rest", "offer"]
