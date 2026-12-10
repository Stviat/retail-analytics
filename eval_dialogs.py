"""Evaluate real multi-turn API responses; gold fields are never sent to the API."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def score(expected,response):
    status=response.get("status")
    if status!=expected["status"]:
        if status=="answer" and expected["status"]=="clarify":return "guessed_metric"
        if status=="clarify" and expected["status"]=="answer":return "unneeded_clarification"
        return "wrong_status"
    state=response.get("state",{})
    for key,value in expected.get("state",{}).items():
        if state.get(key)!=value:return "wrong_state"
    if status!="answer":return "clarified_needs_wording_review" if status=="clarify" else "correct"
    result=response.get("result") or {}
    current=result.get("current") or {}
    for key in ("store","metric"):
        if key in expected and result.get(key)!=expected[key]:return "wrong_scope_or_metric"
    for key in ("start","end_exclusive","cutoff_exclusive","cents"):
        if key in expected and current.get(key)!=expected[key]:return "wrong_amount_or_dates"
    if "entry_ids" in expected:
        entries=current.get("entries")
        if entries is None or sorted(r["event_id"] for r in entries)!=sorted(expected["entry_ids"]):
            return "wrong_entries"
    return "correct"


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("output",type=Path)
    p.add_argument("--cases",type=Path,default=Path(__file__).with_name("dialog-cases-v1.json"))
    p.add_argument("--url",default="http://127.0.0.1:8001/chat")
    p.add_argument("--database",type=Path,help="Use respond/infer directly with this local ledger; still calls the real model")
    p.add_argument("--repeats",type=int,default=3)
    args=p.parse_args()
    if not 1<=args.repeats<=10:p.error("repeats must be 1..10")
    data=json.loads(args.cases.read_text(encoding="utf-8"))
    ids=[c["id"] for c in data["cases"]]
    if len(ids)!=len(set(ids)):raise ValueError("duplicate case ids")
    dataset_sha=hashlib.sha256(args.cases.read_bytes()).hexdigest()
    sources={name:hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
             for name in ("retail_chat.py","refund_evidence.py","metric_query.py","ledger.py","eval_dialogs.py")}
    counts=Counter()
    with args.output.open("x",encoding="utf-8") as dest:
        for repeat in range(args.repeats):
            for case in data["cases"]:
                state={}
                for turn_number,turn in enumerate(case["turns"],1):
                    # Only the preceding response state is used, never gold state.
                    payload=dict(message=turn["message"],reference_day=data["reference_day"],state=state)
                    request=Request(args.url,data=json.dumps(payload).encode(),headers={"Content-Type":"application/json"})
                    try:
                        if args.database:
                            from retail_chat import Turn,respond
                            response=respond(Turn.model_validate(payload),args.database)
                            response["state"]=response["state"].model_dump(mode="json")
                        else:
                            with urlopen(request,timeout=60) as r:response=json.load(r)
                        outcome=score(turn["expected"],response)
                        state=response["state"]
                    except Exception as exc:
                        response={"error_type":type(exc).__name__,"http_status":getattr(exc,"status_code",None)}
                        if hasattr(exc,"model_diagnostics"):response["diagnostics"]=exc.model_diagnostics
                        code=response.get("diagnostics",{}).get("code")
                        outcome="model_contract_error" if code in {"model_schema","model_response_contract"} else "service_error"
                    record=dict(case_id=case["id"],family=case["family"],repeat=repeat+1,turn=turn_number,
                                request=payload,response=response,expected=turn["expected"],outcome=outcome,
                                dataset_sha256=dataset_sha,source_sha256=sources)
                    dest.write(json.dumps(record,ensure_ascii=False)+"\n")
                    dest.flush()
                    counts[outcome]+=1
                    print(case["id"],repeat+1,turn_number,outcome,flush=True)
                    if outcome in {"service_error","model_contract_error"}:break
    print(json.dumps(dict(counts),ensure_ascii=False))
    print("Clarification wording needs human review; injected tests and context-rule actions are not model accuracy.")


if __name__=="__main__":main()
