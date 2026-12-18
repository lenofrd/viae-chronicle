"""Read-only annual breakdown of habitat, ingestion and plant turnover."""
from collections import Counter
import json
import sys

from scripts.compare_history import reader
from vale.core.calendar import DAYS_PER_YEAR


def annual(db):
    areas, types, cover = {}, {}, {}
    year = 1
    flows = Counter()

    def snapshot():
        area = Counter()
        for key, size in areas.items():
            area[types[key]] += size
        return dict(year=year, area_px=area, cover=sum(areas[k]*cover[k] for k in areas)/sum(areas.values()),
                    **flows)

    sql = """SELECT tick,event_type,payload FROM events WHERE
             event_type GLOB 'vegetation_*' OR event_type='wildlife_fed' ORDER BY id"""
    for day, kind, raw in db.execute(sql):
        if day > year * DAYS_PER_YEAR:
            yield snapshot()
            year += 1
            flows.clear()
        p = json.loads(raw)
        key = p.get("patch_id")
        if "cover" in p:
            cover[key] = p["cover"]
        if kind == "vegetation_patch_initialized":
            areas[key] = p["area_px"]
            types[key] = p["community_type"]
        elif kind == "vegetation_succession":
            types[key] = p["to_type"]
            flows["transitions"] += 1
        elif kind == "vegetation_grown":
            flows["growth_kg"] += p["amount"]
        elif kind == "vegetation_litter_fallen":
            flows["loss_kg"] += p["litter_amount"] + p["respiration_amount"]
        elif kind == "wildlife_fed":
            flows["ingested_kg"] += p["granted"]
            flows["unmet_kg"] += p["demand"] - p["granted"]
        if "source_cover_after" in p:
            cover[p["source_patch"]] = p["source_cover_after"]
            cover[p["target_patch"]] = p["target_cover_after"]
    if areas:
        yield snapshot()


if __name__ == "__main__":
    with reader(sys.argv[1]) as conn:
        print(json.dumps(list(annual(conn))))
