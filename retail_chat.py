import json
import os
import hashlib
from time import perf_counter
from uuid import uuid4
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import duckdb
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from metric_query import CATALOG, query
from refund_evidence import refund_day_span, unscoped_deduction, cash_period_conflict


MODEL = "deepseek-flash"
METRIC = Literal["paid", "cash_net", "order_net"]


class State(BaseModel):
    model_config = ConfigDict(extra="forbid")
    store: str | None = Field(default=None, max_length=64)
    start: date | None = None
    end: date | None = None
    metric: METRIC | None = None
    cutoff: date | None = None
    grain: Literal["day", "period"] = "period"
    compare: bool = False
    refund_basis_pending: bool = False
    refund_period_pending: bool = False


class Turn(BaseModel):
    message: str = Field(min_length=1, max_length=1500)
    reference_day: date
    state: State = Field(default_factory=State)


class Decision(State):
    action: Literal["update", "clarify", "unsupported"]
    metric_evidence: str = Field(default="", max_length=200)
    question: str = Field(default="", max_length=250)
    refund_basis: Literal["unspecified", "refund_day", "payment_order", "exclude_refunds"] | None = None


PROMPT = """你解析零售问数，只输出本轮增改的字段组成的 JSON。输入包含上轮状态、参考日期和本轮原话。
不要返回金额、SQL。支持的指标仅 paid=实付，cash_net=按期间实际发生的收退，order_net=按原支付订单归集后续退款。
“卖了多少钱/销售额/净额”本身有歧义，新提问遇到这种表达应显式传 metric:null 以便追问。
确定指标时必须把能区分口径的本轮原话放进 metric_evidence；不得用字段名代替原话。
继承上轮未改字段：省略它们。否定原指标但没指定新指标时传 metric:null。切换门店只改store。
日期 start 含、end 不含。上周是参考日所在周的前一自然周，周一为首日。cutoff 是退款观察截止日，不含当天。
用户指定截至某日含当天，则 cutoff 填次日。不知道门店或日期不要编造。
grain 可为 day/period；compare 为布尔。利润、库存、客单价等未登记问题返回 unsupported。
action 通常 update。多个门店或时间互相冲突时返回 clarify 和一个具体的 question，不执行查询。
例如参考日2026-11-09，问“S01上周卖了多少钱”输出
{"action":"update","store":"S01","start":"2026-11-02","end":"2026-11-09","metric":null}。
追答“按实际收退算”输出 {"action":"update","metric":"cash_net","metric_evidence":"实际收退"}。
"""

PROMPT += """
退款单独判断：只要用户明确要扣退货、退费或退单，却未说退款归哪个期间，输出 action=update、
refund_basis=unspecified、metric=null；仍要提取门店和日期。泛指销售不提退款则省略 refund_basis。
区间修饰销售，不等于区间也修饰退款。实付不扣退款选 exclude_refunds。
如果明确按退钱发生时间记账、谈期间真实资金收退或说明与购买日无关，选 refund_day；
如果只跟踪期间付款的那批订单及其后续退款，选 payment_order。根据整句判定归属，包括否定和排除。
只要归属和查询范围清楚就用 action=update。metric_evidence 摘录能说明归属的连续原话；
提到要减退款本身不能当成归属证据。refund_basis 与 metric 分别对应 refund_day=cash_net、
payment_order=order_net、exclude_refunds=paid。上例“按实际收退算”同时输出 refund_basis=refund_day。
上轮 refund_basis_pending=true 时，前者指退款发生日，后者指原支付订单。只改门店日期时保留原状态。
"""

PROMPT += """
区分收款与退款：销售期间的“收的钱、收款、进账”只限定支付一侧，不会自动限定退款一侧。
只有退款本身明确按发生期间或原支付订单归属时才选择净额口径；否则追问。
metric_evidence必须逐字复制一个连续原文片段，不能删掉重复的时间词、拼接片段或概括改写。
"""

PROMPT += "\n输出必须满足以下JSON结构；枚举取值不是字段名。仍然只输出本轮增改字段：\n" + json.dumps(Decision.model_json_schema(),ensure_ascii=False)

REFUND_QUESTION = "这段时间的销售要扣退款。你想扣这段时间实际退回的钱，还是扣这段时间付款的订单后来发生的退款？"
REFUND_METRICS = {"refund_day": "cash_net", "payment_order": "order_net", "exclude_refunds": "paid"}


def api_key():
    return os.environ.get("DEEPSEEK_API_KEY", "").strip()


def model_error(status, message, code, **diagnostics):
    error=HTTPException(status,message)
    error.model_diagnostics={"code":code,**diagnostics}
    return error


def infer(turn, *, usage=None):
    key = api_key()
    if not key:
        raise HTTPException(503, "服务还未配置 DEEPSEEK_API_KEY。")
    payload = {"model": MODEL, "messages": [
        {"role": "system", "content": PROMPT},
        {"role": "user", "content": turn.model_dump_json()}],
        "thinking": {"type": "disabled"}, "response_format": {"type": "json_object"},
        "temperature": 0, "max_tokens": 450}
    try:
        for attempt in range(2):
            req = Request("https://api.deepseek.com/chat/completions",
                          data=json.dumps(payload).encode(), headers={"Authorization": "Bearer " + key,
                                                                     "Content-Type": "application/json"})
            if usage is not None:usage["api_calls"]=attempt+1
            with urlopen(req, timeout=35) as r:
                data = json.load(r)
            if usage is not None:
                for name,value in data.get("usage", {}).items():
                    if name in {"prompt_tokens", "completion_tokens", "total_tokens",
                                "prompt_cache_hit_tokens", "prompt_cache_miss_tokens"} and type(value) is int:
                        usage[name]=usage.get(name,0)+value
            choice = data["choices"][0]
            if choice["finish_reason"] != "stop":
                raise ValueError("incomplete response")
            content=choice["message"]["content"]
            try:
                return Decision.model_validate_json(content)
            except ValidationError as exc:
                if attempt:raise
                fields=[{"path":list(e["loc"]),"type":e["type"]}
                        for e in exc.errors(include_input=False,include_url=False)]
                if usage is not None:usage["schema_repair_calls"]=1
                # Retry only schema errors, once. Do not silently drop or infer
                # fields. The original question/state stay unchanged.
                payload["messages"] += [
                    {"role":"assistant","content":content},
                    {"role":"user","content":json.dumps({"validation_errors":fields,
                     "instruction":"仅修复JSON结构并重新输出完整本轮字段，保持原用户语义；无法确定的业务口径继续追问。"},ensure_ascii=False)}]
    except HTTPError as exc:
        raise model_error(502, f"DeepSeek 请求失败（HTTP {exc.code}），请检查密钥、余额或限流状态。",
                          "provider_http",provider_status=exc.code) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise model_error(503, "暂时无法连接 DeepSeek，可重试本轮。","provider_transport") from exc
    except ValidationError as exc:
        # Store paths/types only: never persist raw input values or credentials.
        fields=[{"path":list(e["loc"]),"type":e["type"]} for e in exc.errors(include_input=False,include_url=False)]
        raise model_error(502,"模型未返回有效的查询字段，请重试本轮。","model_schema",fields=fields) from exc
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        raise model_error(502, "模型未返回有效的查询字段，请重试本轮。","model_response_contract") from exc


def respond(turn, database, interpret=infer):
    started = perf_counter()
    usage = {}
    trace = dict(trace_id=uuid4().hex, schema_version=1,
                 prompt_sha256=hashlib.sha256(PROMPT.encode()).hexdigest(),
                 decision_source="model" if interpret is infer else "injected",
                 guard_reasons=[], model_selection_blocked=False)
    # A relative answer only refers to the two choices we actually displayed.
    # No model should invent its ordering when there is no pending question.
    ordinal = turn.message.strip().rstrip("。.!！ ")
    options = {"前者":"refund_day", "第一个":"refund_day",
               "后者":"payment_order", "第二个":"payment_order"}
    if ordinal in options:
        trace["decision_source"] = "context_rule"
        if turn.state.refund_basis_pending:
            patch = Decision(action="update", refund_basis=options[ordinal], metric_evidence=turn.message)
        else:
            patch = Decision(action="clarify", question="这里还没有待选择的两个退款口径，请说明按退款发生日还是原支付订单核算。")
            trace["guard_reasons"].append("ordinal_without_pending_question")
    else:
        patch = infer(turn, usage=usage) if interpret is infer else interpret(turn)
    trace.update(proposed=patch.model_dump(mode="json", exclude_unset=True),
                 inference_seconds=round(perf_counter()-started, 6), usage=usage or None,
                 cost=None, query_seconds=None)
    updates = patch.model_dump(exclude_unset=True, exclude={
        "action", "metric_evidence", "question", "refund_basis", "refund_basis_pending", "refund_period_pending"
    })
    if patch.action == "unsupported":
        trace.update(total_seconds=round(perf_counter()-started, 6), outcome="unsupported")
        return {"status": "unsupported", "message": "目前可查询实付、当期净收款和当期支付订单净额。",
                "state": turn.state, "trace":trace}
    quoted = bool(patch.metric_evidence.strip()) and patch.metric_evidence in turn.message
    trace["evidence_is_original_substring"] = quoted
    recovered=refund_day_span(turn.message)
    if (not quoted and recovered and patch.refund_basis=="refund_day" and patch.action=="update"):
        # The model paraphrased its quote. Accept only an independently matched
        # explicit timing span from the actual user text, not fuzzy string repair.
        quoted=True
        trace["recovered_refund_day_evidence"]=recovered
        trace["guard_reasons"].append("explicit_refund_day_recovered_from_source")
    if patch.refund_basis=="refund_day" and unscoped_deduction(turn.message):
        updates.update(metric=None,refund_basis_pending=True)
        trace["guard_reasons"].append("deduction_does_not_specify_refund_timing")
    elif patch.refund_basis == "unspecified":
        updates.update(metric=None, refund_basis_pending=True)
        trace["guard_reasons"].append("refund_basis_unspecified")
    elif patch.refund_basis in REFUND_METRICS and quoted:
        updates.update(metric=REFUND_METRICS[patch.refund_basis], refund_basis_pending=False)
    elif patch.metric in ("cash_net", "order_net") or patch.refund_basis in ("refund_day", "payment_order"):
        updates.update(metric=None, refund_basis_pending=True)
        trace["guard_reasons"].append("net_metric_without_grounded_basis")
    elif patch.metric and not quoted:
        updates["metric"] = None
        trace["guard_reasons"].append("metric_evidence_missing")
    elif patch.metric == "paid":
        updates["refund_basis_pending"] = False
    try:
        state = State.model_validate({**turn.state.model_dump(), **updates})
    except ValidationError as exc:
        raise HTTPException(502, "模型返回的状态不可用，请重试。") from exc

    conflict = cash_period_conflict(turn.message, state.start, state.end, turn.reference_day) if state.metric == "cash_net" else None
    if conflict:
        trace["guard_reasons"].append("cash_flow_refund_period_conflict")
        trace["period_conflict"] = conflict
        # Discard contested dates, retaining the unambiguous store/basis. A later
        # store-only update must not silently revive either disputed interval.
        state = state.model_copy(update={"start":None, "end":None, "refund_period_pending":True})
    elif turn.state.refund_period_pending and state.start and state.end:
        if "start" in updates and "end" in updates:
            state = state.model_copy(update={"refund_period_pending":False})

    def reply(status, message, result=None):
        trace.update(total_seconds=round(perf_counter()-started, 6), outcome=status,
                     effective_metric=state.metric,
                     model_selection_blocked=bool(trace["decision_source"] != "context_rule"
                                                  and patch.metric and not state.metric))
        return dict(status=status, message=message, state=state, result=result, model=MODEL, trace=trace)

    if patch.action == "clarify":
        return reply("clarify", patch.question or "请具体说明要查的门店、期间或指标。")
    if state.refund_period_pending:
        return reply("clarify", "收款区间和退款发生周不一致。当期净收款要求收款、退款使用同一期间，你要统一按哪一周算？跨期相减暂不支持。")
    if not state.store:
        return reply("clarify", "你想查哪家门店？")
    if not state.start or not state.end:
        return reply("clarify", "你想查哪一段日期？")
    if not state.metric:
        if state.refund_basis_pending:
            return reply("clarify", REFUND_QUESTION)
        return reply("clarify", "你想看顾客实付、这段时间实际收款减退款，还是这段时间成交的订单扣除后续退款后的净额？")
    try:
        query_started = perf_counter()
        with closing(duckdb.connect(str(database), read_only=True)) as db:
            last_batch = db.execute("SELECT MAX(day) FROM batches WHERE store=?", [state.store]).fetchone()[0]
            if not last_batch:
                return reply("clarify", "没有找到这家门店的批次，请核对门店编号。")
            cutoff = state.cutoff or max(state.end, last_batch + timedelta(days=1))
            if not state.start < state.end <= cutoff or (cutoff-state.start).days > 366:
                return reply("clarify", "请核对起止日期和退款截止日。当前问数支持一年内的观察范围。")
            result = query(db, state.store, state.start, state.end, cutoff, state.metric,
                           state.grain, state.compare, details=True)
        trace["query_seconds"] = round(perf_counter()-query_started, 6)
    except ValueError as exc:
        return reply("clarify", str(exc))
    except (duckdb.CatalogException, duckdb.IOException) as exc:
        raise HTTPException(503, "门店数据库暂不可用。") from exc
    current = result["current"]
    scope = f"{state.store}，{state.start} 至 {state.end-timedelta(days=1)}"
    name = CATALOG[state.metric][0]
    if current["gaps"]:
        g = current["gaps"][0]
        return reply("incomplete", f"{scope}的{name}暂不可报。{g['day']} 的 {g['kind']} 批次：{g['reason']}。", result)
    return reply("answer", f"{scope}的{name}为 {Decimal(current['cents']) / 100:.2f} 元。", result)
