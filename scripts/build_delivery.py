"""Derive delivery tables from a completed world and its independently simulated repeat."""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

from scripts import course_audit, experience_audit, habitat_history, history_index, life_audit
from scripts import social_history, starvation_audit, valley_archive
from scripts.compare_history import reader
from scripts.regression import regression


def dump(path, value):
    with path.open("x", encoding="utf8") as f:
        json.dump(value, f, ensure_ascii=False)


def validate_sources(source, repeat, cache):
    with ZipFile(source / "source.zip") as a, ZipFile(repeat / "source.zip") as b:
        if a.namelist() != b.namelist() or any(a.read(n) != b.read(n) for n in a.namelist()):
            raise ValueError("different source archives")
    with ZipFile(cache) as archive:
        assets = json.loads(archive.read("runtime.json"))["sha256"]
        for name, expected in assets.items():
            if hashlib.sha256(archive.read(name)).hexdigest() != expected:
                raise ValueError(name)
    return len(assets)


def build(source, repeat, index, cache):
    assets = validate_sources(source, repeat, cache)
    replay = regression(source, repeat)
    history_index.build(source, index)
    dump(index / "replay.json", dict(**replay, assets=assets))
    with reader(source / "events.db") as original:
        dump(index / "habitat.json", list(habitat_history.annual(original)))
    for name, inspect in (("social_history", social_history.audit), ("course_audit", course_audit.audit),
                          ("nutrition", starvation_audit.audit),
                          ("life", life_audit.audit), ("choices", experience_audit.check)):
        result = inspect(source)
        dump(index / (name+".json"), result)
        if result.get("errors"):
            raise ValueError((name,result["errors"][:3]))
    if (source / "preferences.json").exists():
        from scripts.drive_audit import verify
        dump(index / "preferences.json", verify(source))
    summary = valley_archive.check(source,index)
    if summary["errors"]:
        raise ValueError(summary["errors"][:3])
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for field in ("source", "repeat", "index", "cache"):
        p.add_argument(field, type=Path)
    build(**vars(p.parse_args()))
