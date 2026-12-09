"""Load one complete source snapshot and report which amounts it supports."""
import csv
import json
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

KINDS = ("payments", "refunds")
FIELDS = ["store", "day", "event_id", "order_id", "cents"]
METRICS = ("实付金额", "当期净收款", "当期支付订单截至快照净额")


def days(start, end):
    while start < end:
        yield start
        start += timedelta(days=1)


def partition_path(root, store, day, kind):
    # The store code is an identifier in the export format.
    if not isinstance(store, str) or not store.isascii() or not store.isalnum():
        raise ValueError("门店编码须为 ASCII 字母或数字")
    if kind not in KINDS or date.fromisoformat(day).isoformat() != day:
        raise ValueError("批次类型或日期错误")
    return Path(root) / store / day / (kind + ".csv")


def read_partition(path, batch):
    if not path.is_file():
        return [], "缺少文件"
    rows = []
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            if reader.fieldnames != FIELDS:
                return [], "表头不符"
            for r in reader:
                amount = int(r["cents"])
                if (None in r or r["store"] != batch["store"] or r["day"] != batch["day"]
                        or not r["event_id"] or not r["order_id"] or amount < 0
                        or amount > 2**63 - 1):
                    return [], "事件字段或批次归属错误"
                if batch["kind"] == "payments" and r["event_id"] != r["order_id"]:
                    return [], "每笔成功支付须使用订单号作为业务键"
                rows.append((r["event_id"], r["order_id"], amount))
    except (ValueError, TypeError, UnicodeError, csv.Error):
        return [], "事件格式错误"
    counts = Counter(r[0] for r in rows)
    expected = set(batch["ids"])
    issues = []
    if len(rows) != len(expected):
        issues.append("笔数不符")
    if any(n > 1 for n in counts.values()):
        issues.append("重复业务键")
    if expected - counts.keys():
        issues.append("缺少业务键")
    if counts.keys() - expected:
        issues.append("额外业务键")
    if sum(r[2] for r in rows) != batch["cents"]:
        issues.append("金额不符")
    return rows, "、".join(issues)


def ingest(db, root):
    """Atomically replace the entire snapshot; missing or invalid batches are unavailable."""
    root = Path(root)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    stores = manifest["stores"]
    if not stores or len(set(stores)) != len(stores):
        raise ValueError("门店清单无效")
    db.execute("BEGIN")
    try:
        db.execute("CREATE OR REPLACE TABLE stores (store VARCHAR PRIMARY KEY)")
        db.execute("""CREATE OR REPLACE TABLE batches (
            store VARCHAR, day DATE, kind VARCHAR, issue VARCHAR,
            PRIMARY KEY(store, day, kind))""")
        db.execute("""CREATE OR REPLACE TABLE events (
            store VARCHAR, day DATE, kind VARCHAR, id VARCHAR, order_id VARCHAR, cents BIGINT)""")
        db.executemany("INSERT INTO stores VALUES (?)", [(s,) for s in stores])
        for b in manifest["batches"]:
            key = (b["store"], b["day"], b["kind"])
            ids = b["ids"]
            if (key[0] not in stores or not isinstance(ids, list)
                    or not all(isinstance(k, str) and k for k in ids)
                    or len(set(ids)) != len(ids) or type(b["cents"]) is not int or b["cents"] < 0):
                raise ValueError("来源清单无效")
            rows, issue = read_partition(partition_path(root, *key), b)
            db.execute("INSERT INTO batches VALUES (?, ?, ?, ?)", (*key, issue))
            if rows and not issue:
                db.executemany("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)",
                               [(*key, *r) for r in rows])
        db.execute("""UPDATE batches SET issue = '跨日重复业务键'
            WHERE (store, day, kind) IN (
                SELECT e.store, e.day, e.kind FROM events e JOIN (
                    SELECT store, kind, id FROM events GROUP BY ALL HAVING COUNT(*) > 1
                ) d USING(store, kind, id))""")
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise


AMOUNTS = """
WITH paid AS (
    SELECT order_id, cents FROM events WHERE store=$store AND kind='payments'
    AND day >= $start AND day < $end
), refunds AS (
    SELECT * FROM events WHERE store=$store AND kind='refunds'
    AND day >= $start AND day < $cutoff
), by_order AS (
    SELECT order_id, SUM(cents) AS cents FROM refunds GROUP BY order_id
)
SELECT gross,
    gross - (SELECT COALESCE(SUM(cents), 0) FROM refunds WHERE day < $end),
    (SELECT COALESCE(SUM(p.cents - COALESCE(r.cents, 0)), 0)
     FROM paid p LEFT JOIN by_order r USING(order_id))
FROM (SELECT COALESCE(SUM(cents), 0) AS gross FROM paid) totals
"""


def report(db, store, start, end, cutoff):
    start, end, cutoff = map(date.fromisoformat, (start, end, cutoff))
    if not start < end <= cutoff:
        raise ValueError("快照必须覆盖完整查询期间")
    db.execute("BEGIN")
    try:
        if not db.execute("SELECT 1 FROM stores WHERE store=?", [store]).fetchone():
            raise ValueError("未知门店")
        rows = db.execute("SELECT day, kind, issue FROM batches WHERE store=? AND day>=? AND day<?",
                          [store, start, cutoff]).fetchall()
        amounts = db.execute(AMOUNTS, dict(store=store, start=start, end=end, cutoff=cutoff)).fetchone()
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise
    status = {(day, kind): issue for day, kind, issue in rows}

    def gaps(kind, until):
        result = []
        for day in days(start, until):
            issue = status.get((day, kind), "缺少来源清单")
            if issue:
                result.append((store, day.isoformat(), kind, issue))
        return result

    pay = gaps("payments", end)
    needed = (pay, pay + gaps("refunds", end), pay + gaps("refunds", cutoff))
    return {name: {"cents": None if missing else int(amount), "gaps": missing}
            for name, amount, missing in zip(METRICS, amounts, needed)}
