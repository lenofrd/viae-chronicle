"""Read a delivered world without importing the simulator or touching its databases."""
import argparse
import csv
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parent


def database(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def show(value):
    print(json.dumps(value, indent=2, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="按年份、事件号、居民或家庭查看溪谷镇历史")
    query = parser.add_mutually_exclusive_group(required=True)
    query.add_argument("--event", type=int, help="原始事件号")
    query.add_argument("--person", help="居民编号或完整姓名，重名显示全部匹配项")
    query.add_argument("--family", help="家庭编号")
    query.add_argument("--year", type=int, help="年末统计和家庭库存")
    query.add_argument("--day", type=int, help="当天的自然与人口记录")
    parser.add_argument("--from-day", type=int, default=1)
    parser.add_argument("--to-day", type=int, default=2147483647)
    parser.add_argument("--kind", help="附带指定类型的原始事件")
    parser.add_argument("--limit", type=int, default=20)
    version = parser.add_mutually_exclusive_group()
    version.add_argument("--valley", action="store_true", help="查询正式修正版")
    version.add_argument("--individual", action="store_true", help="查询个人生产偏好世界")
    args = parser.parse_args()
    if not 1 <= args.limit <= 10000 or args.from_day > args.to_day:
        parser.error("检查日期范围与输出条数 (1–10000)")
    root = ROOT / "valley" if args.valley else ROOT / "individual" if args.individual else ROOT
    index = root / "index"
    world = root / "world"
    if args.year is not None:
        with (index / "years.csv").open(encoding="utf-8-sig") as f:
            row = next((x for x in csv.DictReader(f) if int(x["year"]) == args.year), None)
        if row is None:
            parser.error("超出档案年份")
        homes = json.loads((index / "assets.json").read_text(encoding="utf8"))
        show(dict(summary=row, households=[x for x in homes if x["day"] == int(row["day"])]))
        return
    with database(world / "events.db") as db:
        def event(eid):
            row = db.execute("select tick,event_type,payload from events where id=?", (eid,)).fetchone()
            if row is None:
                parser.error("查无事件")
            return dict(id=eid, day=row[0], kind=row[1], data=json.loads(row[2]))

        if args.event is not None:
            show(event(args.event))
            return
        if args.day is not None:
            days = json.loads((world / "report.json").read_text(encoding="utf8"))["daily"]
            if not 1 <= args.day <= len(days):
                parser.error("超出模拟日期")
            show(days[args.day - 1])
            if args.kind:
                for eid, in db.execute("select id from events where tick=? and event_type=? order by id limit ?",
                                       (args.day, args.kind, args.limit)):
                    show(event(eid))
            return
        data = json.loads((index / "archive.json").read_text(encoding="utf8"))
        entries = data["people"] if args.person else data["families"]
        target = args.person or args.family
        matches = [k for k,x in entries.items() if k == target or x.get("name") == target]
        if not matches:
            parser.error("查无记录")
        with database(index / "index.db") as ref:
            for k in matches:
                entry = entries[k]
                if not args.kind:
                    show(dict(subject=k, **{key:x for key,x in entry.items()
                                            if key not in ("events", "years")}))
                    show([e for e in entry["events"] if args.from_day <= e[0] <= args.to_day][:args.limit])
                else:
                    for eid, in ref.execute("""select event_id from refs where subject=? and kind=?
                            and day between ? and ? order by event_id limit ?""",
                            (k,args.kind,args.from_day,args.to_day,args.limit)):
                        show(event(eid))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf8")
    main()
