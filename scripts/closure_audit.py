"""Verify the repeated closure repair. Report every unmatched row in the old journal."""
from itertools import zip_longest
import json
from pathlib import Path
import sys
from bisect import bisect_left

from scripts.compare_history import reader


def verify(before, after):
    duplicate_ids = []
    removed = []
    remapped = 0
    def original(db):
        closures = {}
        for eid, day, kind, payload in db.execute("SELECT id,tick,event_type,payload FROM events ORDER BY id"):
            if kind == "household_dissolved":
                p = json.loads(payload)
                key = p["household_id"]
                if key in closures:
                    if (closures[key] != day or p["reason"] != "all_dead"
                            or any(p["assets"].values()) or p["debts"]):
                        raise ValueError(("non-empty or asynchronous duplicate", eid))
                    duplicate_ids.append([eid, day, key, p["last_member_id"]])
                    removed.append(eid)
                    continue
                closures[key] = day
            yield day, kind, payload

    with reader(before / "events.db") as a, reader(after / "events.db") as b:
        new = b.execute("SELECT tick,event_type,payload FROM events ORDER BY id")
        for n, (old, current) in enumerate(zip_longest(original(a), new), 1):
            if (old and current and old != current and old[:2] == current[:2]
                    and old[1] in ("rumor_spread", "clan_mediation_convened")):
                p = json.loads(old[2])
                source = p["source_event_id"]
                if source in removed:
                    raise ValueError(("lost reference", n))
                p["source_event_id"] = source - bisect_left(removed, source)
                if p == json.loads(current[2]):
                    ref = b.execute("SELECT event_type FROM events WHERE id=?", (p["source_event_id"],)).fetchone()
                    if ref != (p["source_event_type"],):
                        raise ValueError(("invalid source", n))
                    remapped += 1
                    continue
            if old != current:
                raise ValueError((n, old and old[:2], current and current[:2]))
    return dict(matched=n, duplicate_ids=duplicate_ids, remapped_references=remapped)


if __name__ == "__main__":
    print(json.dumps(verify(*map(Path, sys.argv[1:]))))
