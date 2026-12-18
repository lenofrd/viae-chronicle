"""Compare all committed simulation events through the reference's last day."""
from contextlib import closing
from scripts.evidence import Journal
from itertools import zip_longest
import json
from pathlib import Path
import sqlite3
import sys


def compare(reference, candidate):
    end = reference.execute("SELECT max(tick) FROM events").fetchone()[0]
    if end is None:
        raise ValueError("empty reference")
    sql = "SELECT id,tick,event_type,payload FROM events WHERE tick<=? ORDER BY id"
    journal = Journal()
    streams = [map(tuple, db.execute(sql, (end,))) for db in (reference, candidate)]
    for index, (left, right) in enumerate(zip_longest(*streams), 1):
        if left != right:
            raise ValueError((index, left and left[:2], right and right[:2]))
        journal.add(*left)
    return journal.result()


def reader(path):
    return closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True))


if __name__ == "__main__":
    with reader(sys.argv[1]) as old, reader(sys.argv[2]) as new:
        print(json.dumps(compare(old, new)))
