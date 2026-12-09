"""Read-only retail metric queries. All amounts are integer cents and date ends are exclusive."""
from decimal import Decimal, ROUND_HALF_UP

from ledger import METRICS, days


CATALOG = {
    "paid": (METRICS[0], "期间支付成功金额合计，按支付日归集"),
    "cash_net": (METRICS[1], "期间支付 − 期间退款，各按资金实际发生日归集"),
    "order_net": (METRICS[2], "期间支付 − 对应订单在截止日前的退款，均归回原支付日"),
}

# Each row contributes exactly once. Refunds may be split across days.
ENTRIES = """
WITH paid AS (
    SELECT day, id, order_id, cents FROM events
    WHERE store=$store AND kind='payments' AND day >= $start AND day < $end
), refunds AS (
    SELECT day, id, order_id, cents FROM events
    WHERE store=$store AND kind='refunds' AND day >= $start AND day < $cutoff
), entries AS (
    SELECT day AS bucket, day, 'payments' AS kind, id, order_id, cents FROM paid
    UNION ALL
    SELECT day, day, 'refunds', id, order_id, -cents FROM refunds
    WHERE $metric='cash_net' AND day < $end
    UNION ALL
    SELECT p.day, r.day, 'refunds', r.id, r.order_id, -r.cents
    FROM refunds r JOIN paid p USING (order_id)
    WHERE $metric='order_net' AND r.day >= p.day
)
"""


def period(db, store, start, end, cutoff, metric, grain, details):
    refund_end = cutoff if metric == "order_net" else end
    statuses = {(day, kind): issue for day, kind, issue in db.execute(
        "SELECT day, kind, issue FROM batches WHERE store=? AND day>=? AND day<?",
        [store, start, refund_end]).fetchall()}
    gaps = []
    missing = {"payments": set(), "refunds": set()}
    for kind, until in (("payments", end), ("refunds", refund_end)):
        if kind == "refunds" and metric == "paid":
            continue
        for day in days(start, until):
            issue = statuses.get((day, kind), "缺少来源清单")
            if issue:
                gaps.append({"day": day.isoformat(), "kind": kind, "reason": issue})
                missing[kind].add(day)

    params = dict(store=store, start=start, end=end, cutoff=cutoff, metric=metric)
    daily = dict(db.execute(ENTRIES + "SELECT bucket, SUM(cents) FROM entries GROUP BY bucket",
                            params).fetchall())
    result = {"start": start.isoformat(), "end_exclusive": end.isoformat(),
              "cutoff_exclusive": cutoff.isoformat(), "complete": not gaps,
              "cents": None if gaps else sum(daily.values()), "gaps": gaps}
    if grain == "day":
        last_missing_refund = max(missing["refunds"], default=None)
        rows = []
        for day in days(start, end):
            unavailable = day in missing["payments"] or day in missing["refunds"]
            if metric == "order_net" and last_missing_refund and day <= last_missing_refund:
                unavailable = True
            rows.append({"day": day.isoformat(), "cents": None if unavailable else daily.get(day, 0)})
        result["days"] = rows
    if details:
        # Avoid presenting incomplete or rejected batches as verified evidence.
        result["entries"] = None
        if not gaps:
            rows = db.execute(ENTRIES + "SELECT * FROM entries ORDER BY bucket, day, kind, id",
                              params).fetchall()
            result["entries"] = [
                dict(bucket=b.isoformat(), event_day=d.isoformat(), kind=k,
                     event_id=i, order_id=o, signed_cents=c) for b, d, k, i, o, c in rows
            ]
    return result


def query(db, store, start, end, cutoff, metric, grain="period", compare=False, details=False):
    if metric not in CATALOG or grain not in ("period", "day"):
        raise ValueError("未知指标或统计粒度")
    if not start < end <= cutoff:
        raise ValueError("要求起始日 < 结束日 ≤ 数据截止日，两个截止日均不含当天")
    span = end - start
    if compare and (start.toordinal() <= span.days):
        raise ValueError("日期范围无法覆盖上一期")
    db.execute("BEGIN")
    try:
        if not db.execute("SELECT 1 FROM stores WHERE store=?", [store]).fetchone():
            raise ValueError("未知门店")
        current = period(db, store, start, end, cutoff, metric, grain, details)
        output = {"store": store, "metric": metric, "name": CATALOG[metric][0],
                  "formula": CATALOG[metric][1], "unit": "CNY cents", "grain": grain,
                  "current": current}
        if compare:
            previous = period(db, store, start-span, start, cutoff-span, metric, grain, details)
            a, b = current["cents"], previous["cents"]
            delta = None if a is None or b is None else a-b
            rate = None
            if delta is None:
                reason = "至少一期数据不完整"
            elif b <= 0:
                reason = "上期金额为零或负数，仅报告差额"
            else:
                rate = str((Decimal(delta)*100/Decimal(b)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
                reason = None
            output["comparison"] = {"previous": previous, "delta_cents": delta,
                                    "change_percent": rate, "rate_unavailable_reason": reason,
                                    "basis": "相邻等长期间，退款观察截止日同步平移"}
        db.execute("COMMIT")
        return output
    except Exception:
        db.execute("ROLLBACK")
        raise
