from types import SimpleNamespace as NS

import pytest

from scripts.water_plan_experiment import WaterTrial, daily_rate, forecast


def test_rate_uses_person_days_and_does_not_learn_starvation():
    water = NS(daily_consumption_per_member=1, water_per_meal=0.5)
    assert daily_rate([], water, 0.25) == 1.125
    assert daily_rate([(4, 0)] * 28, water, 0.25) == 1.125
    assert daily_rate([(1, 1), (4, 1)], water, 0.25) == pytest.approx(1.2)


def test_shortage_is_first_day_that_cannot_be_fully_supplied():
    assert forecast(270, 2, 1, 2, []) == (182, 271)
    assert forecast(270, 184, 1, 2, []) == (182, None)
    assert forecast(630, 182, 1, 2, []) == (182, 721)


def test_extra_member_counted_only_after_possible_arrival():
    assert forecast(270, 2, 1, 2, [317])[0] == 182 + 45
    assert forecast(270, 2, 1, 2, [362])[0] == 182
    assert forecast(270, 2, 1, 2, [270]) == (273, 270)


@pytest.mark.parametrize("distance,expected", [(2.5, 5), (2.501, 204.75)])
def test_only_long_trips_trigger_winter_plan(distance, expected):
    trial = WaterTrial("plan")
    trial.module = NS(_spatial=NS(travel_tu=lambda *_: distance))
    trial.previous = lambda *_: 5
    water = NS(daily_consumption_per_member=1, water_per_meal=0.5, household_stock_target=5)
    tuning = NS(water=water, action=NS(tu_cost={"collect_water": 1}),
                physiology=NS(daily_meals_per_member=0.25))
    world = NS(current_tick=270, config=NS(natural_params=NS(
        climate_evolution=NS(seasons={"winter": NS(work_window_tu=6)}))))
    home = NS(household_id="h", home_node="home", water=0)
    trial.plan(world, home, [NS(sex=NS(value="male"))] * 2, tuning)
    assert trial.target(NS(agent=home), tuning) == expected


def test_treatment_and_controls_use_separate_targets():
    tuning = NS(water=NS(household_stock_target=5))
    p = NS(agent=NS(household_id="h"), household_daily_water_need=3, season_progress=0.5)
    for mode, expected in [("plan", 172), ("fixed", 165), ("base", 135)]:
        trial = WaterTrial(mode)
        assert trial.mode == "cooperate"
        assert trial.water_metrics is not trial.metrics
        trial.previous = lambda *_: 135
        trial.targets["h"] = 172
        assert trial.target(p, tuning) == expected
