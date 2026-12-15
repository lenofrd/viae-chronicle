from types import SimpleNamespace

from scripts.food_experiment import redistribute


def home(name, grain=0, fish=0):
    return SimpleNamespace(household_id=name, grain=grain, fish=fish)


def test_aid_uses_only_surplus_and_preserves_each_resource():
    donor = home("donor", grain=1.25, fish=15)
    recipient = home("recipient", grain=0.38)
    moved = redistribute([recipient, donor], {"donor": 25, "recipient": 50}, ["grain", "fish"])
    assert moved == 500
    assert (donor.grain, donor.fish) == (0, 11.25)
    assert (recipient.grain, recipient.fish) == (1.63, 3.75)


def test_aid_respects_four_day_trigger_and_twelve_day_target():
    donor = home("donor", grain=50)
    at_trigger = home("four", grain=1)
    below = home("below", grain=0.99)
    homes = [donor, at_trigger, below]
    needs = {h.household_id: 25 for h in homes}
    assert redistribute(homes, needs, ["grain"]) == 201
    assert (at_trigger.grain, below.grain, donor.grain) == (1, 3, 47.99)
    assert redistribute(homes, needs, ["grain"]) == 0


def test_scarce_aid_prioritizes_fewer_days_not_absolute_stock():
    donor = home("donor", grain=12.25)
    large = home("large", grain=1.5)
    small = home("small", grain=0.9)
    needs = {"donor": 25, "large": 75, "small": 25}
    assert redistribute([small, large, donor], needs, ["grain"]) == 100
    assert (large.grain, small.grain, donor.grain) == (2.5, 0.9, 11.25)
