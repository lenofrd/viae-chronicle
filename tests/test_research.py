import pytest

from scripts.research import candidates, compare, scan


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
