from types import SimpleNamespace

import pytest

from scripts.wage_experiment import WageTrial


def trial(mode):
    t = WageTrial(mode)
    t.homes = {"worker": SimpleNamespace(grain=0.0), "payer": SimpleNamespace(grain=100.0)}
    t.fields_food = ["grain"]
    t.need = {"worker": 100, "payer": 100}
    t.active = set(t.homes)
    return t


@pytest.mark.parametrize("mode, wages", [
    ("share", [0, 0, 0]), ("daily", [2, 4, 6]), ("advance", [6, 6, 6]),
])
def test_same_wage_different_timing(mode, wages):
    t = trial(mode)
    for day, wage in enumerate(wages, start=31):
        assert t.contract("worker", day) == (None if mode == "share" else "payer")
        assert t.homes["worker"].grain == wage
        assert t.homes["payer"].grain == 100 - wage
    assert not t.pending


def test_rejects_insufficient_reserve_and_secure_worker():
    t = trial("advance")
    t.homes["payer"].grain = 95.99
    assert t.contract("worker", 31) is None
    t.homes["payer"].grain = 96
    t.homes["worker"].grain = 60
    assert t.contract("worker", 32) is None
    t.homes["worker"].grain = 59.99
    assert t.contract("worker", 33) == "payer"
    assert t.homes["payer"].grain == 90


def test_unfinished_advance_expires_at_autumn_without_seizing_food():
    t = trial("advance")
    t.contract("worker", 180)
    t.installed = True
    world = SimpleNamespace(current_tick=181, config=SimpleNamespace(
        agents=SimpleNamespace(tuning=SimpleNamespace(
            physiology=SimpleNamespace(food_fields=["grain"])))))
    for key, home in t.homes.items():
        home.household_id = key
    t(world, list(t.homes.values()), t.need)
    assert t.unworked == {"payer": 400}
    assert not t.pending
    assert t.homes["worker"].grain == 6


def test_harvest_assigns_only_paid_jobs_to_payer_and_preserves_reaper_fee():
    t = trial("daily")
    t.labor["field"].update(worker=3, payer=1)
    t.claims["field"]["worker", "payer"] = 2
    shares = t.distribute("field", 10000, {}, "payer")
    assert shares == {"worker": 2000, "payer": 8000}
    assert t.earned == {"payer": 4000}
    assert not t.claims


def test_expired_employer_claim_does_not_destroy_grain():
    t = trial("daily")
    t.active.remove("payer")
    t.labor["field"].update(worker=1)
    t.claims["field"]["worker", "payer"] = 1
    assert t.distribute("field", 15500, {}, "worker") == {"worker": 15500}
    assert t.expired == 1
