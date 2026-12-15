from types import SimpleNamespace

import pytest

from scripts.winter_experiment import AUTUMN, FIRST_JOB, SIGN, WinterTrial
from scripts.winter_water_probe import WaterProbe


@pytest.mark.parametrize("reserve", [None, 110])
def test_water_probe_preserves_contract_booking(reserve):
    probe = WaterProbe(reserve)
    probe.reserve([])
    assert probe.orders == {}
    assert probe.reserve_days == reserve


def trial():
    t = WinterTrial(True)
    t.installed = True
    t.homes = {key: SimpleNamespace(household_id=key, grain=stock)
               for key, stock in [("A", 12), ("B", 1), ("C", 96)]}
    t.need = dict.fromkeys(t.homes, 100)
    t.fields_food = ["grain"]
    return t


def test_scarce_funds_go_to_shortest_runway_before_work_starts():
    t = trial()
    t.reserve([(12, "A"), (1, "B")])
    assert t.contracts == [[SIGN, "B", "C", 600, 100, 100]]
    assert t.pending == {"B": ("C", 3)}
    assert t.rejected == {"A": "no_funding"}
    assert t.homes["C"].grain == 90
    assert t.homes["B"].grain == 7


def test_first_three_jobs_do_not_trigger_double_payment():
    t = trial()
    t.reserve([(1, "B")])
    for day in range(FIRST_JOB, FIRST_JOB + 3):
        assert t.contract("B", day) == "C"
    assert t.pending == {}
    assert t.received["B"] == 600
    assert t.orders["B"]["worked"] == [391, 392, 393]


def test_autumn_writes_off_only_unfinished_work():
    t = trial()
    t.reserve([(1, "B")])
    with pytest.raises(ValueError):
        t.contract("B", FIRST_JOB - 1)
    t.contract("B", FIRST_JOB)
    world = SimpleNamespace(current_tick=AUTUMN, config=SimpleNamespace(
        agents=SimpleNamespace(tuning=SimpleNamespace(
            physiology=SimpleNamespace(food_fields=["grain"])))))
    t(world, list(t.homes.values()), t.need)
    assert not t.pending
    assert t.unworked == {"C": 400}
    assert t.homes["B"].grain == 7
