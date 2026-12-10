"""Build synthetic exports, import a directory, or demonstrate the missing-refund case."""
import argparse
import csv
import json
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
from ledger import FIELDS, KINDS, days, ingest, partition_path, report


START, END, CUTOFF = "2026-11-02", "2026-11-09", "2026-11-16"
PAYMENTS = [("2026-10-31", "A", "A", 10000), ("2026-11-03", "B", "B", 20000)]
REFUNDS = [("2026-11-05", "R1", "A", 3000), ("2026-11-10", "R2", "B", 5000)]


def make_export(root, payments=PAYMENTS, refunds=REFUNDS, stores=("S01", "S02"), *,
                data_start="2026-10-31", data_end=CUTOFF):
    first, last = date.fromisoformat(data_start), date.fromisoformat(data_end)
    if first >= last or (last-first).days > 366:
        raise ValueError("样本日期范围应为 1 至 366 天，结束日不含当天")
    for row in (*payments, *refunds):
        if not first <= date.fromisoformat(row[0]) < last:
            raise ValueError("事件日期不在样本范围内，不能静默丢弃")
    root = Path(root)
    root.mkdir(exist_ok=True, parents=True)
    if any(root.iterdir()):
        raise ValueError("请指定空目录，避免覆盖已有数据")
    manifest = {"stores": list(stores), "batches": []}
    for store in stores:
        for day in days(first, last):
            for kind, events in zip(KINDS, (payments, refunds)):
                selected = [r for r in events if r[0] == day.isoformat() and store == "S01"]
                path = partition_path(root, store, day.isoformat(), kind)
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("w", encoding="utf-8", newline="") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(FIELDS)
                    writer.writerows((store, *row) for row in selected)
                manifest["batches"].append(dict(store=store, day=day.isoformat(), kind=kind,
                                                ids=[r[1] for r in selected], cents=sum(r[3] for r in selected)))
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def show(db):
    for name, result in report(db, "S01", START, END, CUTOFF).items():
        if result["gaps"]:
            print(name, "暂不可报", *[" / ".join(g) for g in result["gaps"]])
        else:
            print(name, f'{result["cents"] / 100:.2f} 元')


def demo():
    with TemporaryDirectory() as folder, closing(duckdb.connect()) as db:
        root = Path(folder)
        make_export(root)
        path = partition_path(root, "S01", "2026-11-04", "refunds")
        empty_batch = path.read_bytes()
        for scenario in ("完整上传", "周三退款表漏传", "补传零笔退款"):
            if scenario == "周三退款表漏传":
                path.unlink()
            elif scenario == "补传零笔退款":
                path.write_bytes(empty_batch)
            ingest(db, root)
            print(scenario)
            show(db)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("demo")
    commands.add_parser("sample").add_argument("directory")
    load = commands.add_parser("import")
    load.add_argument("directory")
    load.add_argument("database")
    args = parser.parse_args()
    if args.action == "demo":
        demo()
    elif args.action == "sample":
        make_export(args.directory)
    else:
        with closing(duckdb.connect(args.database)) as connection:
            ingest(connection, args.directory)
            show(connection)
