"""Compare different revisions against an immutable reference, without changing either run."""
import argparse
import gzip
import json
from pathlib import Path

from scripts.compare_history import compare, reader
from scripts.evidence import checksum, compare_reports, load, validate_report


def regression(reference, candidate):
    if (reference / "events.db").samefile(candidate / "events.db"):
        raise ValueError("an independent run is required")
    left, right = map(validate_report, (reference, candidate))
    compare_reports(left, right)
    with reader(reference / "events.db") as a, reader(candidate / "events.db") as b:
        result = compare(a, b)
        if result != dict(through=left["days"], events=left["events"], digest=left["digest"]):
            raise ValueError("history does not match reports")
        if b.execute("SELECT count(*) FROM events").fetchone()[0] != result["events"]:
            raise ValueError("extra replay events")
    # A repeat with observations disabled need not have snapshots.
    snapshots = sorted({p.name for p in reference.glob("day-*.json.gz")} &
                       {p.name for p in candidate.glob("day-*.json.gz")})
    for name in snapshots:
        runtime = name.replace("day-", "runtime-").removesuffix(".gz")
        if load(reference / runtime) != load(candidate / runtime):
            raise ValueError(("random state or runtime mismatch", name))
        with gzip.open(reference / name) as x, gzip.open(candidate / name) as y:
            if json.load(x) != json.load(y):
                raise ValueError(("world state mismatch", name))
    result["paired_snapshots"] = len(snapshots)
    result["runs"] = [
        dict(source=load(d / "inputs.json")["source_sha256"], report=checksum(d / "report.json"),
             configuration=r.get("configuration"))
        for d, r in ((reference, left), (candidate, right))
    ]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    print(json.dumps(regression(args.reference, args.candidate), indent=2))
