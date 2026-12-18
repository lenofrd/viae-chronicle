"""Build an external event index and life summaries without writing to the simulation."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sqlite3

from scripts.compare_history import reader
from scripts.history import reconstruct
from vale.core.calendar import DAYS_PER_YEAR


def references(value, ids):
    if isinstance(value, dict):
        for k, v in value.items():
            if k in ids:
                yield k
            yield from references(v, ids)
    elif isinstance(value, list):
        for item in value:
            yield from references(item, ids)
    elif isinstance(value, str) and value in ids:
        yield value


def build(source, output):
    output.mkdir(parents=True)
    history = reconstruct(source)
    report = json.loads((source / "report.json").read_text(encoding="utf8"))
    people, families = history["people"], history["families"]
    keys = set(people) | set(families)
    digest = hashlib.sha256()
    actions = defaultdict(Counter)
    totals = Counter()
    errors = history["errors"]
    for uid, person in people.items():
        person["children"] = []
        person["years"] = {}
    for uid, person in people.items():
        for parent in person["parents"]:
            if parent in people:
                people[parent]["children"].append(uid)
            else:
                errors.append(["missing parent", uid, parent])
    index = sqlite3.connect(output / "index.db")
    try:
        index.executescript("""
          CREATE TABLE refs(subject TEXT, event_id INTEGER, day INTEGER, kind TEXT,
                            PRIMARY KEY(subject,event_id)) WITHOUT ROWID;
          CREATE TABLE days(day INTEGER PRIMARY KEY, first_event INTEGER, last_event INTEGER);
        """)
        last = count = 0
        with reader(source / "events.db") as db, index:
            for eid, tick, kind, raw in db.execute("SELECT id,tick,event_type,payload FROM events ORDER BY id"):
                count += 1
                digest.update(f"{tick}\t{kind}\t{raw}\n".encode())
                if eid != count or tick < last or tick > last + 1:
                    raise ValueError(("discontinuous stream", eid, tick, last))
                if tick != last:
                    if last:
                        index.execute("UPDATE days SET last_event=? WHERE day=?", (eid-1, last))
                    index.execute("INSERT INTO days VALUES(?,?,NULL)", (tick, eid))
                    last = tick
                totals[kind] += 1
                if kind.startswith(("vegetation_", "wildlife_")):
                    continue
                p = json.loads(raw)
                subjects = set(references(p, keys))
                index.executemany("INSERT INTO refs VALUES(?,?,?,?)",
                                  [(s, eid, tick, kind) for s in sorted(subjects)])
                uid = p.get("agent_id")
                if uid in people and p.get("agent_name"):
                    people[uid]["name"] = p["agent_name"]
                if kind == "agent_action_taken":
                    if uid not in people:
                        errors.append(["unknown actor", eid, uid])
                        continue
                    person = people[uid]
                    if (person["born"] or 0) > tick or (person["died"] and tick > person["died"]):
                        errors.append(["outside lifetime", eid, uid])
                    actions[uid, (tick-1)//DAYS_PER_YEAR+1][p["action"]] += 1
                    person.setdefault("first_action", [tick, eid])
                    person["last_action"] = [tick, eid]
            index.execute("UPDATE days SET last_event=? WHERE day=?", (count, last))
        if count != report["events"] or last != report["days"] or digest.hexdigest() != report["digest"]:
            raise ValueError("manifest and event stream differ")
        for (uid, year), summary in actions.items():
            people[uid]["years"][year] = summary
        history["event_counts"] = totals
        history["references"] = index.execute("SELECT count(*) FROM refs").fetchone()[0]
        (output / "archive.json").write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf8")
    finally:
        index.close()
    if errors:
        raise ValueError(errors[:3])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.source, args.output)
