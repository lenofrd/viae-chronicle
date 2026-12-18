"""Verify a changed choice against that resident's preceding fishing receipts."""
from collections import Counter, defaultdict, deque
import gzip
import json
from math import isclose
from pathlib import Path
import sys

from scripts.compare_history import reader


def winner(change, learned):
    scores = {}
    for job, candidate in change["options"].items():
        if candidate == "infeasible" or candidate["time"] > change["time"] + 1e-9:
            continue
        value = candidate["score"] if learned or job != "fish" else change["prior_score"]
        scores[job] = value + (change["bonus"] if change["task"] == job else 0)
    return max(scores, key=scores.get)


def check(directory):
    argv = json.loads((directory / "inputs.json").read_text(encoding="utf8"))["command"]
    lifetime = float(argv[argv.index("--memory-days")+1])
    with gzip.open(directory / "switches.json.gz") as source:
        changes = json.load(source)
    pending = {(r["day"], r["person"], r["slot"]): r for r in changes}
    if len(pending) != len(changes):
        raise ValueError("duplicate slot")
    receipts = defaultdict(lambda: deque(maxlen=17))
    evidence = []
    counts = Counter()
    with reader(directory / "events.db") as db:
        sql = """SELECT id,tick,event_type,payload FROM events
                 WHERE event_type IN ('agent_action_taken','gather_fail','gather_success')
                 ORDER BY id"""
        for eid, day, kind, raw in db.execute(sql):
            p = json.loads(raw)
            uid = p["agent_id"]
            if kind != "agent_action_taken":
                if p["action"] == "fish":
                    receipts[uid].append((day, eid, p.get("amount", 0)))
                continue
            change = pending.pop((day, uid, p["slot"]), None)
            if change is None:
                continue
            history = [r for r in receipts[uid] if r[1] < eid]
            # Gather results are logged before the corresponding action, so
            # remove the current receipt when reconstructing the prior belief.
            if p["action"] == "fish":
                history = history[:-1]
            history = history[-16:]
            samples = [[tick, catch / change["portion"]] for tick, _, catch in history]
            if samples != change["samples"]:
                raise ValueError(("experience mismatch", eid, samples, change["samples"]))
            prior = change["prior"]
            weights = [0.5 ** ((day-t)/lifetime) for t, _ in samples]
            ratio = (4 + sum(w*x/prior for w, (_, x) in zip(weights, samples))) / (4+sum(weights))
            if not isclose(ratio, change["ratio"]) or winner(change, False) != change["without"]:
                raise ValueError(("counterfactual mismatch", eid))
            if winner(change, True) != change["chosen"] or change["chosen"] != p["action"]:
                raise ValueError(("choice mismatch", eid))
            counts[change["without"]+"->"+change["chosen"]] += 1
            evidence.append([eid, [r[1] for r in history]])
    if pending or not evidence:
        raise ValueError(("missing evidence", len(pending)))
    return dict(counts=counts, evidence=evidence)


if __name__ == "__main__":
    print(json.dumps(check(Path(sys.argv[1]))))
