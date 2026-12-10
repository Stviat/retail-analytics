"""Small source-text checks for refund timing, not a general semantic parser."""
import re
from datetime import timedelta


PERIOD = r"(?:上周|本周|当周|这周|那一周|同一周|那七天|这段时间|该期间|期间|当期)"
REFUND_DAY = re.compile(
    rf"{PERIOD}(?:实际|真正)?(?:发生的|付出去的)?(?:退款|退费|退回(?:去)?的钱)|"
    r"(?:退款|退钱|退费)(?:真正|实际)?发生(?:的)?(?:日期|时间|日)|"
    r"(?:钱)?哪天退回[^，。；]*就记哪天|当天退的钱就算当天|按实际收退"
)
COHORT = re.compile(r"原(?:支付)?订单|原单|(?:付款|支付|成交).{0,12}(?:订单|单子|那批|那拨)|这些(?:订单|单子)")


def refund_day_span(message):
    for match in REFUND_DAY.finditer(message):
        # Reject a locally negated positive-looking phrase. Compound cases that
        # cannot be established by this rule remain the model's responsibility.
        prefix=message[max(0,match.start()-8):match.start()]
        if not re.search(r"不是|不要|别按|不按|并非",prefix):
            return match.group()
    return None


def unscoped_deduction(message):
    generic = re.search(r"(?:减去|减掉|扣掉|扣除|扣|减|抵完)(?:了)?(?:退款|退费|退货|退单)",message)
    return bool(generic and not refund_day_span(message) and not COHORT.search(message))


CALENDAR_WEEK = re.compile(r"上上周|上周|本周|这周")


def week_interval(label, reference_day):
    monday = reference_day - timedelta(days=reference_day.weekday())
    offset = {"上上周": -14, "上周": -7, "本周": 0, "这周": 0}[label]
    start = monday + timedelta(days=offset)
    return start, start + timedelta(days=7)


def cash_period_conflict(message, start, end, reference_day):
    """Detect explicit refund weeks outside a cash-flow query, not every date mention.

    Payment-order cohorts may legitimately include later refunds. Call this only
    for cash_net. Unknown/complex time language is left to normal clarification.
    """
    if not start or not end:
        return None
    # Two separately requested periods are a comparison, not a single mixed sum.
    if re.search(r"(?:分别|对比|比较)(?:上上周|上周|本周|这周)(?:和|与|、)(?:上上周|上周|本周|这周)", message):
        return None
    for clause in re.split(r"[，,。；;]", message):
        for match in CALENDAR_WEEK.finditer(clause):
            prefix = clause[:match.start()]
            tail = clause[match.end():]
            if re.search(r"不是|不要|不扣|不含|别扣|排除", prefix[-12:]):
                continue
            # Require a refund event immediately scoped by this week. A payment
            # date in '上周订单本周退款' cannot masquerade as the refund date.
            event = re.match(r"(?:实际|真正)?(?:发生的|发生|付出去的|退回的|的)?(?:退款|退费)", tail)
            if event and week_interval(match.group(), reference_day) != (start, end):
                return {"refund_week": match.group(), "source": match.group()+event.group(),
                        "query_start": start.isoformat(), "query_end_exclusive": end.isoformat()}
    return None
