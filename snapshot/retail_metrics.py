"""离线复算。输入已对账的事件，时间均为北京时间，截止点不含，金额单位为分。"""
import sqlite3
from contextlib import closing
from datetime import date


PAYMENTS = [("A", "2026-10-31", 10000), ("B", "2026-11-03", 20000)]
REFUNDS = [("R1", "A", "2026-11-05", 3000), ("R2", "B", "2026-11-10", 5000)]

QUERY = """
WITH week_orders AS (
    SELECT id, amount FROM payments WHERE day >= :start AND day < :end
), week_receipts AS (
    SELECT COALESCE(SUM(amount), 0) AS total FROM week_orders
), week_refunds AS (
    SELECT COALESCE(SUM(amount), 0) AS total FROM refunds
    WHERE day >= :start AND day < :end
), refunds_by_order AS (
    SELECT order_id, SUM(amount) AS total FROM refunds
    WHERE day < :as_of GROUP BY order_id
)
SELECT week_receipts.total, week_receipts.total - week_refunds.total,
       (SELECT COALESCE(SUM(w.amount - COALESCE(r.total, 0)), 0)
        FROM week_orders w LEFT JOIN refunds_by_order r ON r.order_id = w.id)
FROM week_receipts CROSS JOIN week_refunds
"""


def calculate(payments, refunds, start="2026-11-02", end="2026-11-09", as_of="2026-11-16"):
    if not date.fromisoformat(start) < date.fromisoformat(end) <= date.fromisoformat(as_of):
        raise ValueError("快照必须覆盖完整查询期间")
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("CREATE TABLE payments(id TEXT PRIMARY KEY NOT NULL, day TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount >= 0))")
        db.execute("CREATE TABLE refunds(id TEXT PRIMARY KEY NOT NULL, order_id TEXT NOT NULL REFERENCES payments(id), day TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount >= 0))")
        db.executemany("INSERT INTO payments VALUES (?, ?, ?)", payments)
        db.executemany("INSERT INTO refunds VALUES (?, ?, ?, ?)", refunds)
        return db.execute(QUERY, {"start": start, "end": end, "as_of": as_of}).fetchone()


if __name__ == "__main__":
    labels = ("本周实付", "本周净收款", "本周支付订单截至快照净额")
    for label, amount in zip(labels, calculate(PAYMENTS, REFUNDS)):
        print(f"{label} {amount / 100:.2f} 元")
