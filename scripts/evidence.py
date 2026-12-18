"""Deterministic evidence boundaries shared by recording, restart and delivery."""
from hashlib import sha256, file_digest
import json
from zipfile import ZipFile

from pydantic_core import to_jsonable_python


def checksum(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def configuration(cfg):
    raw = json.dumps(to_jsonable_python(vars(cfg)), sort_keys=True, allow_nan=False,
                     separators=(",", ":"))
    return sha256(raw.encode()).hexdigest()


def engine(archive, *, normalize_python=False):
    digest = sha256()
    with ZipFile(archive) as z:
        for name in sorted(z.namelist()):
            if name.startswith(("src/vale/", "config/")):
                data = z.read(name)
                if normalize_python and name.endswith(".py"):
                    data = data.replace(b"\r\n", b"\n")
                digest.update(name.encode() + b"\0" + sha256(data).digest())
    return digest.hexdigest()


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def receipt(folder):
    return {name: checksum(folder / name) for name in ("inputs.json", "report.json", "ledger.json.gz")}


def validate_report(folder):
    inputs = load(folder / "inputs.json")
    report = load(folder / "report.json")
    if checksum(folder / "source.zip") != inputs["source_sha256"]:
        raise ValueError("changed source archive")
    if inputs["seed"] != report["seed"] or inputs["days"] != report["days"]:
        raise ValueError("run identity mismatch")
    days = report["days"]
    if days < 1 or [row["day"] for row in report["daily"]] != list(range(1, days+1)):
        raise ValueError("incomplete daily record")
    if any((report["errors"], report["human"]["issues"], report["nature"]["errors"],
            report["pools"]["errors"], report["snapshot_errors"],
            report["human"]["untyped_reconciliation"])):
        raise ValueError(f"unreconciled evidence in {folder}")
    if "format" in inputs or "configuration" in report or (folder / "complete.json").exists():
        if inputs.get("format") != 1 or inputs["configuration"] != report["configuration"]:
            raise ValueError("unsupported format or changed configuration")
        if inputs["engine"] != engine(folder / "source.zip"):
            raise ValueError("wrong engine fingerprint")
        if load(folder / "complete.json") != receipt(folder):
            raise ValueError("changed run artifacts")
        for day, expected in report["checkpoints"].items():
            if any(expected[k] != v for k, v in checkpoint(folder, int(day)).items()):
                raise ValueError(("changed checkpoint", day))
    return report


class Journal:
    """Validate ordering and exactly-once terminal events in a single forward pass."""

    def __init__(self):
        self.digest = sha256()
        self.count = self.day = 0
        self.closed = set()

    def add(self, eid, day, kind, raw):
        if eid != self.count + 1 or day < 1 or day not in (self.day, self.day+1):
            raise ValueError(("journal discontinuity", eid, day))
        if kind in ("agent_died", "household_dissolved"):
            field = "agent_id" if kind == "agent_died" else "household_id"
            key = kind, json.loads(raw)[field]
            if key in self.closed:
                raise ValueError(("duplicate termination", eid, key))
            self.closed.add(key)
        elif kind == "debt_written_off":
            p = json.loads(raw)
            if not p.get("resource") or not p.get("debt_id") or not p["amount"] > 0:
                raise ValueError(("invalid write-off", eid))
        self.digest.update(f"{day}\t{kind}\t{raw}\n".encode())
        self.count, self.day = eid, day

    def result(self):
        return dict(through=self.day, events=self.count, digest=self.digest.hexdigest())


def prefix(conn, day, *, journal=None):
    journal = Journal() if journal is None else journal
    for row in conn.execute("SELECT id,tick,event_type,payload FROM events WHERE tick<=? ORDER BY id", (day,)):
        journal.add(*row)
    if journal.day != day:
        raise ValueError("missing checkpoint day")
    return journal.result()


def checkpoint(folder, day):
    return dict(state=checksum(folder / f"day-{day:05}.json.gz"),
                runtime=checksum(folder / f"runtime-{day:05}.json"))


def compare_reports(a, b):
    if "configuration" in a and "configuration" in b and a["configuration"] != b["configuration"]:
        raise ValueError("different effective configurations")
    for key in ("days", "seed", "events", "digest", "modules", "nature", "pools", "human"):
        if a[key] != b[key]:
            raise ValueError(("repeat", key))
    for x, y in zip(a["daily"], b["daily"], strict=True):
        for key in (x.keys() | y.keys()) - {"seconds", "bytes"}:
            if key not in x or key not in y or x[key] != y[key]:
                raise ValueError(("daily mismatch", x["day"], key))


def restart_contract(source, day, cfg):
    """Check the pre-intervention state. Legacy runs use their own journal as witness."""
    inputs = load(source / "inputs.json")
    report = validate_report(source)
    if inputs.get("format") == 1:
        if inputs["uninhabited"] or inputs["custom_step"]:
            raise ValueError("branch requires a standard inhabited run")
        if inputs["configuration"] != configuration(cfg):
            raise ValueError("cannot reconstruct effective configuration")
        expected = report["checkpoints"].get(str(day))
        if not expected:
            raise ValueError("checkpoint not recorded")
        return {k: expected[k] for k in ("through", "events", "digest")}
    from scripts.compare_history import reader
    for root in (source.parent, source.parent.parent):
        manifest = root / "SHA256SUMS"
        if manifest.exists():
            hashes = dict(reversed(line.split("  ", 1)) for line in manifest.read_text(encoding="utf8").splitlines())
            for name in ("inputs.json", "report.json", "events.db", f"day-{day:05}.json.gz", f"runtime-{day:05}.json"):
                path = source / name
                if hashes.get(path.relative_to(root).as_posix()) != checksum(path):
                    raise ValueError(f"legacy manifest mismatch: {name}")
            break
    else:
        raise ValueError("unsealed legacy checkpoint: use its frozen source")
    with reader(source / "events.db") as db:
        return prefix(db, day)
