"""Failure reproductions for the research boundary. No seed packs or delivered saves needed."""
import ast
import gzip
from itertools import product
import json
from pathlib import Path
from types import SimpleNamespace as NS
from zipfile import ZipFile

import pytest

from scripts import evidence
from scripts.experience_trial import experiment
from scripts.regression import regression
from vale.contracts.resources import ResourceService
from vale.core.event_log import EventLog
from vale.domains.society.agents.actions import plan_meal
from vale.world.xigu import validate_gathering


def test_whole_mixed_partial_and_empty_meals():
    for amounts in product((0, 1, 24, 50, 99, 100, 101), repeat=4):
        stocks = dict(zip("abcd", amounts))
        for price in (0, 50, 100):
            updates, relief = plan_meal([(k, v / 100) for k, v in stocks.items()], price / 100)
            after = stocks | {k: round(v * 100) for k, v in updates.items()}
            due = min(price, sum(amounts))
            assert sum(amounts) - sum(after.values()) == due
            assert all(0 <= after[k] <= stocks[k] for k in stocks)
            assert relief == pytest.approx(due / price if price else 0)
            whole = next((k for k, v in stocks.items() if v >= price), None)
            if whole:
                assert after[whole] == stocks[whole] - price
            else:
                for k in stocks:
                    used = min(due, stocks[k])
                    assert after[k] == stocks[k] - used
                    due -= used


def test_duplicate_stock_and_nonfinite_values_are_rejected_before_writing():
    with pytest.raises(ValueError):
        plan_meal([("grain", .5), ("grain", .5)], 1)
    with pytest.raises(ValueError):
        ResourceService.harvest(None, "river", float("nan"))
    log = EventLog()
    try:
        with pytest.raises(ValueError), log.batch():
            log.append(1, "debit", {"amount": 3})
            log.append(1, "credit", {"amount": float("inf")})
        assert not log.all()
    finally:
        log.close()


def test_hunting_requires_game_and_single_owner():
    hunt = NS(target_node="ridge", harvests_resource_type="game", output_field="meat")
    pool = NS(restricted=False, resource_type="herbs_and_hardwood")
    with pytest.raises(ValueError):
        validate_gathering({"hunt": hunt}, {"ridge": pool})
    pool.resource_type = "game"
    validate_gathering({"hunt": hunt}, {"ridge": pool})
    world = NS(state=NS(environment=NS(ecological_resources={"ridge": pool}),
                        wildlife=NS(pools={"ridge": pool})))
    with pytest.raises(ValueError, match="ambiguous"):
        ResourceService.harvest(world, "ridge", 1)


@pytest.mark.parametrize("kind,field", [("agent_died", "agent_id"), ("household_dissolved", "household_id")])
def test_terminal_events_once_even_across_days(kind, field):
    journal = evidence.Journal()
    journal.add(1, 1, kind, json.dumps({field: "a"}))
    journal.add(2, 1, kind, json.dumps({field: "b"}))
    with pytest.raises(ValueError, match="duplicate termination"):
        journal.add(3, 2, kind, json.dumps({field: "a"}))


@pytest.mark.parametrize("row", [(2, 1, "x", "{}"), (1, 2, "x", "{}"),
                                 (1, 1, "debt_written_off", '{"debt_id":"1:2","amount":1}')])
def test_missing_id_day_or_resource(row):
    with pytest.raises(ValueError):
        evidence.Journal().add(*row)


def test_observer_cannot_write_into_existing_run(tmp_path):
    with pytest.raises(FileExistsError), experiment(tmp_path, 14):
        pytest.fail("observer opened")
    assert not list(tmp_path.iterdir())


def test_planning_does_not_consult_private_wildlife_state():
    root = Path(__file__).resolve().parents[1] / "src/vale/domains/society/agents"
    for path in root.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf8"))
        for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
            for node in ast.walk(fn):
                if isinstance(node, ast.Attribute):
                    assert node.attr not in {"wildlife", "ecological_resources"}, (path, node.lineno)
                    if node.attr == "encounter_factor":
                        assert fn.name == "_execute_gather", (path, node.lineno)


def recording(folder):
    folder.mkdir()
    with ZipFile(folder / "source.zip", "x") as archive:
        archive.writestr("src/vale/example.py", "x = 1")
    log = EventLog(str(folder / "events.db"))
    try:
        log.append(1, "sample", {"amount": 1})
        prefix = evidence.prefix(log.conn, 1)
    finally:
        log.close()
    with gzip.open(folder / "day-00001.json.gz", "wb") as stream:
        stream.write(b"{}")
    (folder / "runtime-00001.json").write_text("{}")
    (folder / "ledger.json.gz").write_bytes(b"one")
    meta = dict(seed=5, days=1, format=1, engine=evidence.engine(folder / "source.zip"),
                configuration=evidence.configuration(NS(value=1)), custom_step=False, uninhabited=False,
                source_sha256=evidence.checksum(folder / "source.zip"))
    report = dict(days=1, seed=5, configuration=meta["configuration"], events=1, digest=prefix["digest"],
                  daily=[dict(day=1, population=1)], modules=[], errors=[], snapshot_errors=[],
                  human=dict(issues={}, untyped_reconciliation={}), nature=dict(errors=[]), pools=dict(errors=[]),
                  checkpoints={"1": prefix | evidence.checkpoint(folder, 1)})
    for name, data in [("inputs", meta), ("report", report), ("complete", None)]:
        (folder / f"{name}.json").write_text(json.dumps(data or evidence.receipt(folder)), encoding="utf8")
    return folder


@pytest.mark.parametrize("name", ["ledger.json.gz", "source.zip", "day-00001.json.gz", "runtime-00001.json",
                                  "report.json", "inputs.json"])
def test_tampered_artifact(tmp_path, name):
    run = recording(tmp_path / "trial")
    with (run / name).open("ab") as stream:
        stream.write(b" ")
    with pytest.raises(ValueError):
        evidence.validate_report(run)


def test_same_length_wrong_journal_and_configuration(tmp_path):
    a, b = [recording(tmp_path / k) for k in "ab"]
    assert regression(a, b)["events"] == 1
    with pytest.raises(ValueError, match="independent"):
        regression(a, a)
    with pytest.raises(ValueError, match="configuration"):
        evidence.restart_contract(a, 1, NS(value=2))
    expected = evidence.restart_contract(a, 1, NS(value=1))
    log = EventLog(str(b / "events.db"))
    try:
        with log.conn:
            log.conn.execute("UPDATE events SET payload='{}'")
        assert evidence.prefix(log.conn, 1) != expected
    finally:
        log.close()
    with pytest.raises(ValueError):
        regression(a, b)


def test_daily_gap_fails_even_when_both_reports_would_agree(tmp_path):
    a = recording(tmp_path / "a")
    report = evidence.load(a / "report.json")
    report["daily"] = []
    (a / "report.json").write_text(json.dumps(report))
    (a / "complete.json").write_text(json.dumps(evidence.receipt(a)))
    with pytest.raises(ValueError, match="daily"):
        evidence.validate_report(a)

def test_control_meal_day_106():
    # Smallest recorded example with several incomplete stocks.
    closing, fraction = plan_meal([("grain", .95), ("vegetable", .63), ("meat", 0), ("fish", .50)], 1)
    assert closing == {"grain": 0, "vegetable": .58}
    assert fraction == 1


def test_runtime_and_state_are_compared_even_when_event_history_matches(tmp_path):
    a, b = [recording(tmp_path / k) for k in "ab"]
    (b / "runtime-00001.json").write_text('{"rng": 2}')
    report = evidence.load(b / "report.json")
    report["checkpoints"]["1"].update(evidence.checkpoint(b, 1))
    (b / "report.json").write_text(json.dumps(report))
    (b / "complete.json").write_text(json.dumps(evidence.receipt(b)))
    with pytest.raises(ValueError, match="runtime mismatch"):
        regression(a, b)


def test_engine_compatibility_allows_only_python_line_endings(tmp_path):
    def archive(name, code, config):
        path = tmp_path / name
        with ZipFile(path, "x") as z:
            z.writestr("src/vale/core/example.py", code)
            z.writestr("config/example.yaml", config)
        return path

    a = archive("a.zip", b"x=1\n", b"v: 1")
    b = archive("b.zip", b"x=1\r\n", b"v: 1")
    c = archive("c.zip", b"x=1\n", b"v: 2")
    assert evidence.engine(a) != evidence.engine(b)
    assert evidence.engine(a, normalize_python=True) == evidence.engine(b, normalize_python=True)
    assert evidence.engine(a, normalize_python=True) != evidence.engine(c, normalize_python=True)
