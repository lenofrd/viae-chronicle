import pytest

from scripts.research import candidates, compare, scan


def test_private_experience_changes_choice_and_decays():
    from vale.domains.society.agents.perception import expectation
    from scripts.experience_audit import winner

    prior = 0.45
    failures = [(3, 0.0), (3, 0.0)]
    assert expectation([], 5, prior, 14) == prior
    assert expectation(failures, 5, prior, 14) < expectation(failures, 19, prior, 14) < prior
    assert expectation([(3, 1)], 5, prior, 14) > prior
    options = {"hunt": dict(score=100, time=11), "fish": dict(score=1, time=5),
               "farm": dict(score=2, time=5), "eat": "infeasible"}
    row = dict(options=options, time=10, prior_score=3, task="fish", bonus=0.5)
    assert winner(row, False) == "fish"
    assert winner(row, True) == "farm"


def test_evening_trial_runs_before_daily_time_is_cleared():
    from household_helpers import agent_world
    from scripts.joint_audit import attach_evening_trial
    from vale.core.scheduler import run_tick

    w = agent_world(marriage=False)
    mod = next(m for m in w.modules if m.name == "agents")
    seen = []
    attach_evening_trial(mod, lambda world, agents: seen.append(agents._available_tu.copy()))
    run_tick(w)
    assert len(seen) == 1 and "lin_yuan" in seen[0]
    assert not mod._available_tu
    w.event_log.close()


@pytest.mark.parametrize("spare,water,grain,stamina,fed,restored", [
    (1, 5, 1, 80, True, True),
    (0.9, 5, 1, 80, False, False),
    (1, 0, 1, 80, False, False),
    (1, 5, 0.9, 80, False, False),
    (1, 5, 1, 10, True, False),
])
def test_care_trial(spare, water, grain, stamina, fed, restored):
    from household_helpers import agent_world
    from scripts.care_trial import feed
    from vale.core.scheduler import run_tick

    w = agent_world(marriage=False)
    run_tick(w)
    mod = next(m for m in w.modules if m.name == "agents")
    people = w.state.human.agents
    a = people["lin_yuan"]
    home = w.state.human.households[a.household_id]
    helper = a.model_copy(update={"agent_id": "helper", "birth_tick": -9000})
    people[helper.agent_id] = helper
    home.member_ids.append(helper.agent_id)
    mod._available_tu = {"helper": spare}
    a.incapacitated, a.incapacitated_tick, a.death_cause = True, w.current_tick, "starvation"
    a.health, a.hunger, a.stamina = 0, 100, stamina
    w.event_log.append(w.current_tick, "agent_incapacitated", dict(
        agent_id=a.agent_id, cause="starvation", health=0, hunger=100, stamina=stamina))
    home.grain, home.water = grain, water
    home.meat = home.fish = home.vegetable = 0
    feed(w, mod, duration=1)
    assert a.incapacitated is not restored
    assert home.grain == pytest.approx(grain - int(fed))
    assert home.water == pytest.approx(water - int(fed)*w.config.agents.tuning.water.water_per_meal)
    assert bool(w.event_log.by_type("assisted_meal")) == fed
    assert bool(w.event_log.by_type("capacity_restored")) == restored
    from vale.world.replay import rebuild_state
    replay = rebuild_state(w.event_log.all(), w.config).state.human
    projected = replay.agents[a.agent_id]
    assert projected.incapacitated == a.incapacitated
    assert projected.health == a.health
    assert projected.hunger == a.hunger
    assert projected.death_cause == a.death_cause
    if fed:
        assert replay.households[a.household_id].water == home.water
    w.event_log.close()


def test_history_prefix_checks_order_payload_and_day_boundary():
    from scripts.compare_history import compare
    from vale.core.event_log import EventLog

    a, b = EventLog(), EventLog()
    try:
        for log in (a, b):
            log.append(1, "sample", {"count": 1})
        b.append(2, "sample", {"count": 2})
        assert compare(a.conn, b.conn)["events"] == 1
        a.append(2, "sample", {"count": 3})
        with pytest.raises(ValueError):
            compare(a.conn, b.conn)
        a.append(2, "sample", {"count": 2})
        b.append(2, "sample", {"count": 3})
        with pytest.raises(ValueError):
            compare(a.conn, b.conn)
    finally:
        a.close()
        b.close()


def test_pool_audit_requires_matching_recipient_and_stock():
    from scripts.pool_audit import reconcile_pools
    from vale.core.event_log import EventLog

    log = EventLog()
    try:
        log.append(1, "resource_pool_initialized", dict(resource_node="river", pool=dict(
            resource_type="fish", current_stock=5, max_stock=8)))
        key = dict(resource_node="river", amount=2, agent_id="p", household_id="home")
        log.append(1, "resource_harvested", dict(key, stock_before=5, stock_after=3))
        assert reconcile_pools(log.conn)["errors"]
        log.append(1, "gather_success", dict(key, output_before=0, output_after=2, output_field="fish"))
        assert not reconcile_pools(log.conn)["errors"]
        log.append(2, "resource_regenerated", dict(resource_node="river", amount=1,
                                                    stock_before=4, stock_after=5, season="spring"))
        assert reconcile_pools(log.conn)["errors"]
    finally:
        log.close()


def sample():
    events = [[23, "agent_died", {"agent_id": k, "cause": "other"}] for k in ("a", "b")]
    return dict(seed=3, scenario="standard", days=30, targets=[], events=events,
                checks=[[9, "a", "any", 10, 82, 4, 10, 28, 30, 30, 10]])


def test_discovers_without_calendar_or_cause_filter():
    run = sample()
    assert candidates(scan(run)) == ["a"]
    run["events"][1][0] += 1
    assert scan(run) == []


@pytest.mark.parametrize("column,value", [(3, 82), (5, 10), (7, 9), (8, 31), (10, 11)])
def test_no_attribution_without_a_blocked_opportunity(column, value):
    run = sample()
    run["checks"][0][column] = value
    assert not candidates(scan(run))


def test_no_credit_for_disappearance_or_delayed_death():
    trial = sample()
    trial.update(events=[], targets=["a"], changes=1)
    trial["checks"][0][9] = 9
    assert not compare(sample(), trial)["a"]["gained_and_no_death"]
    trial["checks"][0][-1] += 1
    assert compare(sample(), trial)["a"]["gained_and_no_death"]
    trial["events"].append([29, "agent_died", {"agent_id": "a"}])
    assert not compare(sample(), trial)["a"]["gained_and_no_death"]
    trial["seed"] += 1
    with pytest.raises(ValueError):
        compare(sample(), trial)


def test_broken_damage_ledger_is_not_attributed_to_cold():
    run = sample()
    run["events"] = [
        [9, "cold_exposure", dict(agent_id="a", health_before=11, health_after=10, loss=1)],
        [16, "cold_exposure", dict(agent_id="a", health_before=10, health_after=0, loss=10)],
        [16, "agent_incapacitated", dict(agent_id="a")],
    ] + run["events"]
    assert scan(run)[0]["members"]["a"]["cold_chain"]
    run["events"][1][2].update(health_before=8, loss=8)
    assert not scan(run)[0]["members"]["a"]["cold_chain"]


def test_drift_before_gate_is_rejected():
    trial = sample()
    trial.update(targets=["a"], changes=1)
    trial["checks"][0][9] = 9
    trial["checks"][0][3] -= 1
    with pytest.raises(ValueError, match="drift"):
        compare(sample(), trial)


def test_cli_replay_and_offline_scan(tmp_path, monkeypatch, capsys):
    import json
    import sys
    from scripts import research, research_trace

    calls = []

    def collect(seed, days, scenario, targets=()):
        calls.append(list(targets))
        run = sample()
        run.update(digest="abc", seconds=1, event_count=2, stream_bytes=200, stats={})
        if targets:
            run.update(targets=targets, changes=1, events=[])
            run["checks"][0][9:] = [9, 11]
        return run

    monkeypatch.setattr(research_trace, "collect", collect)
    dest = str(tmp_path / "case")
    monkeypatch.setattr(sys, "argv", ["research", "--repeat", "--output", dest])
    research.main()
    summary = json.loads(capsys.readouterr().out)
    assert summary["gained_and_no_death"] == 1
    monkeypatch.setattr(sys, "argv", ["research", "--read", dest])
    research.main()
    assert json.loads(capsys.readouterr().out) == summary
    assert calls == [[], [], ["a"]]


def test_recovery_alert_before_any_death_or_viable_trial():
    from scripts.research import recovery_alerts

    run = sample()
    run["events"] = []
    run["checks"][0][7] = 0
    run["checks"].append([10, *run["checks"][0][1:]])
    assert scan(run) == []
    assert recovery_alerts(run) == [
        dict(stage="any", cap=30, gate=30, first_day=9, people=1)
    ]
    for row in run["checks"]:
        row[8] = 31
    assert recovery_alerts(run) == []


@pytest.mark.parametrize("scenario,water", [
    ("water-base", "base"), ("water-fixed", "fixed"), ("plan", "plan")
])
def test_water_scenarios_preserve_labor_and_wage(scenario, water):
    from scripts.research_trace import Observer

    policy = Observer(scenario, []).policy
    assert (policy.mode, policy.payment, policy.early, policy.water_mode) == (
        "cooperate", "advance", True, water
    )


def test_baseline_only_keeps_unexplained_deaths(tmp_path, monkeypatch, capsys):
    import json
    import sys
    from scripts import research, research_trace

    def baseline(seed, days, scenario):
        return dict(sample(), digest="abc", seconds=1, event_count=2, stream_bytes=200, stats={})

    monkeypatch.setattr(research_trace, "collect", baseline)
    dest = tmp_path / "baseline"
    monkeypatch.setattr(sys, "argv", ["research", "--baseline-only", "--output", str(dest)])
    research.main()
    summary = json.loads(capsys.readouterr().out)
    assert summary["unexplained_in_clusters"] == {"23": {"other": 2}}
    assert summary["candidates"] == 1
    assert summary["gained_and_no_death"] is None
    assert (dest / "base.json.gz").exists()
    assert not (dest / "trial.json.gz").exists()


def test_details_routes_all_scenarios(monkeypatch):
    from scripts import research_trace

    monkeypatch.setattr(research_trace, "simulate", lambda seed, days, share, policy: (share, policy))
    for scenario, (factory, mode) in research_trace.SCENARIOS.items():
        share, policy = research_trace.details(42, 720, scenario)
        assert share == (scenario == "food-share")
        assert type(policy) is (factory or type(None))
        if factory:
            assert policy is not research_trace.details(42, 720, scenario)[1]


def test_resource_plans_ignore_labels_and_require_evidence(tmp_path):
    from scripts.research import diagnose, evaluate, investigate, report

    base = dict(sample(), actions=[
        [20, "a", "home", "borrow_food", 94, 94, 0, 3, 4, 4],
        [20, "a", "home", "rest", 94, 94, 3, 3, 4, 4],
        [19, "b", "other", "farm", 30, 30, 0, 0, 0, 0],
    ], hunger_limit=80, meal_water=1, supply={"20": [200, 4, 1, 1]},
        prefixes={"20": "before"}, free_meals=[], transfers=[], digest="base",
        seconds=1, event_count=2, stream_bytes=200, stats={"alive": 3})
    base["events"].insert(0, [21, "agent_incapacitated", {"agent_id": "a"}])
    diagnosis = diagnose(base, scan(base))
    assert diagnosis["cohort"] == ["a"]
    assert diagnosis["cases"]["a"]["food_borrowed"] == 3
    assert diagnosis["plans"]["travel"]["dates"] == {"a": 20}
    assert diagnosis["plans"]["supply"]["homes"] == ["home"]

    def run(seed, days, scenario, *, relief):
        return dict(base, relief=relief, transfers=[[20, 100]], events=[],
                    discounts={"a": [20, 3, 1]}, digest="changed")

    result = report(base)
    investigate(base, result, tmp_path, run)
    assert set(result["summary"]["trials"]) == {"share", "supply", "travel"}
    assert result["summary"]["trials"]["supply"]["active_at_end"] == 0
    assert result["summary"]["trials"]["travel"]["responded"] == 0
    travel = run(3, 30, "standard", relief=diagnosis["plans"]["travel"])
    travel["actions"] = [*base["actions"], [20, "a", "home", "eat", 94, 34, 3, 2, 4, 3]]
    assert evaluate(base, travel, diagnosis, "travel")["responded"] == 1
    replay = report(base)
    investigate(base, replay, tmp_path)
    assert result == replay
    trial = run(3, 30, "standard", relief=diagnosis["plans"]["share"])
    trial["prefixes"] = {"20": "different"}
    with pytest.raises(ValueError, match="drift"):
        evaluate(base, trial, diagnosis, "share")
    base["supply"]["20"][-1] = 0
    assert "share" not in diagnose(base, scan(base))["plans"]
    base["actions"][0][4] = 75
    assert not diagnose(base, scan(base))["plans"]


def test_audit_separates_free_meals_from_stock_drift():
    from scripts.resource_audit import reconcile

    meal = dict(action="eat", agent_id="a", meal_cost=1, grain_before=.5, grain_after=.5,
                fish_before=.5, fish_after=.5, hunger_before=90, hunger_after=30,
                water_before=1, water_after=.5)
    ledger = dict(fields=["grain", "fish"], water=.5,
                  balances={"0": {"grain": 50, "fish": 50, "water": 100},
                            "1": {"grain": 50, "fish": 50, "water": 50}},
                  events=[[1, "agent_action_taken", meal]])
    audit = reconcile(ledger)
    assert audit["issues"]["meal"][0]["mixed"]
    assert "daily" not in audit["issues"]
    meal.update(grain_after=0, fish_after=0)
    ledger["balances"]["1"] = {"water": 50}
    assert reconcile(ledger)["issues"] == {}


def test_audit_debt_water_and_coin():
    from scripts.resource_audit import reconcile

    ledger = dict(fields=["grain"], balances={"0": {}, "1": {"water": 300, "debt/fish": 75}},
                  events=[
                      [1, "water_withdrawn", dict(amount=3, stock_before=4, stock_after=1, requester_id="h")],
                      [1, "agent_action_taken", dict(action="collect_water", household_id="h",
                                                     water_before=0, water_after=3)],
                      [1, "debt_formed", dict(amount=1, resource="fish")],
                      [1, "debt_collected", dict(amount_paid=.25, resource="fish")],
                      [1, "debt_defaulted", dict(amount=.75, resource="fish")],
                  ])
    assert reconcile(ledger)["issues"] == {}
    ledger["balances"]["1"].update({"coin": 1, "water": 301, "debt/fish": 74})
    assert sorted(reconcile(ledger)["issues"]["daily"]) == [
        [1, "coin", 1], [1, "debt/fish", -1], [1, "water", 1]]


def test_untyped_writeoff_is_not_an_invented_grain_loss():
    from scripts.resource_audit import reconcile

    ledger = dict(fields=["grain"], balances={"0": {"debt/fish": 200}, "1": {}},
                  events=[[1, "debt_written_off", dict(amount=2)]])
    audit = reconcile(ledger)
    assert audit["untyped_reconciliation"] == {1: {"debt/fish": 200}}
    assert set(audit["issues"]) == {"untyped_debt"}
    ledger["events"][0][2]["amount"] = 1
    assert reconcile(ledger)["issues"]["daily"]


def test_compare_uses_evidence_not_report_or_wall_time(tmp_path):
    from scripts.research import replay, save_trace

    old, new = tmp_path / "old", tmp_path / "new"
    base = dict(sample(), digest="fixed", seconds=2, event_count=2, stream_bytes=200, stats={})
    for seconds, directory in enumerate((old, new)):
        directory.mkdir()
        save_trace(directory / "base.json.gz", dict(base, seconds=seconds))

    assert replay(new, reference=old)["summary"]["verified_against"] == str(old)
    with pytest.raises(ValueError, match="distinct"):
        replay(old, reference=old)
    for field, change in (("seed", 5), ("digest", "changed"), ("checks", [])):
        save_trace(new / "base.json.gz", dict(base, **{field: change}))
        with pytest.raises(ValueError, match=field):
            replay(new, reference=old)


def test_compact_ledger_keeps_counts_and_outcomes():
    from scripts.resource_audit import Audit, reconcile

    audit = Audit()
    audit.fields = ["grain"]
    audit.balances = {"0": {}, "1": {"grain": 100}}
    for action in ("rest", "farm", "harvest"):
        audit.record(1, "agent_action_taken", "", dict(action=action, crop="grain", expected_yield=1))
    assert len(audit.events) == 1
    compact = reconcile(vars(audit))
    original = dict(vars(audit), omitted_actions=0, events=audit.events + [
        [1, "agent_action_taken", {"action": kind}] for kind in ("rest", "farm")])
    assert compact == reconcile(original)
    assert compact["counts"]["agent_action_taken"] == 3
    assert not compact["issues"]


def test_home_audit_detects_unrecorded_transfer_even_if_town_balances():
    from scripts.resource_audit import reconcile

    ledger = dict(fields=["grain"], events=[],
                  balances={"0": {"grain": 1000}, "1": {"grain": 1000}},
                  homes={"0": {"a": {"grain": 1000}},
                         "1": {"a": {"grain": 800}, "b": {"grain": 200}}})
    assert reconcile(ledger)["issues"] == {
        "household": [[1, "a", "grain", -200], [1, "b", "grain", 200]]}
    ledger["contracts"] = [[1, "b", "a", 200]]
    assert not reconcile(ledger)["issues"]


def test_inherited_assets_and_liabilities_are_separate():
    from scripts.resource_audit import reconcile

    stock = {"fish": 500, "debt/fish": 200}
    ledger = dict(fields=["fish"], balances={"0": stock, "1": stock},
                  homes={"0": {"a": stock}, "1": {"b": stock}},
                  events=[
                      [1, "inheritance_executed", dict(deceased_household_id="a",
                           heir_household_id="b", item="fish", amount=5)],
                      [1, "debt_transferred", dict(from_household_id="a",
                           to_household_id="b", resource="fish", amount=2)]])
    assert not reconcile(ledger)["issues"]
    ledger["events"].pop()
    assert len(reconcile(ledger)["issues"]["household"]) == 2


def test_wrong_contract_is_visible_even_if_household_totals_match():
    from scripts.resource_audit import audit_loans

    parties = dict(debtor_household_id="a", creditor_household_id="b", resource="fish")
    events = [[1, "debt_formed", dict(parties, debt_id=k, amount=2)] for k in ("x", "y")]
    events.append([1, "debt_repaid", dict(parties, debt_id="y", amount=1, remaining=1)])
    data = dict(events=events, loans={"0": [], "1": [
        ["x", "a", "b", "fish", 200], ["y", "a", "b", "fish", 100]]})
    assert not audit_loans(data)
    events[-1][2]["debt_id"] = "x"
    assert len(audit_loans(data)) == 2


def test_route_audit_detects_duplicate_return_and_market_overtime():
    from scripts.resource_audit import audit_routes

    data = dict(schedule=dict(start=1, first=1, windows={"spring": 10}),
                roads=[["home", "field", 2], ["home", "market", 1]],
                routes=[
                    [1, "a", "farm", "home", "home", "field", "field", 4, 8, 2, 0, 2],
                    [1, "a", "eat", "home", "field", "home", "home", 0, 1, 1, 0, 0]])
    assert not audit_routes(data)
    data["routes"][1][7] = 4
    data["routes"].append([1, "a", "market", "home", "home", "market", "home", 2, 2, None, 0, 0])
    errors = audit_routes(data)
    assert any(row[2:4] == ["eat", "route"] for row in errors)
    assert any(row[2:4] == ["market", "budget"] for row in errors)
