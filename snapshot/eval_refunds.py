"""Run one first turn per TSV row against a running retail chat API."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def score(row, response):
    expected = row["expected"]
    message = response["message"]
    if response["status"] == "clarify":
        if not expected.startswith("clarify"):
            return "unneeded_clarification"
        if "退款" in message and any(word in message for word in ("订单", "原单", "成交", "支付日")):
            return "asked_metric"
        return "review_clarification"
    if response["status"] != "answer":
        return "other"
    if expected.startswith("clarify"):
        return "guessed_metric"
    result = response["result"]
    data = result["current"]
    if (result["metric"] == expected and result["store"] in row["question"]
            and data["start"] == "2026-11-02" and data["end_exclusive"] == "2026-11-09"
            and data["cutoff_exclusive"] == "2026-11-16" and data["cents"] == int(row["yuan"]) * 100):
        return "correct_direct"
    return "wrong_answer"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--url", default="http://127.0.0.1:8001/chat")
    args = parser.parse_args()
    counts = Counter()
    with args.cases.open(encoding="utf-8-sig") as source, args.output.open("x", encoding="utf-8") as dest:
        for row in csv.DictReader(source, delimiter="\t"):
            body = {"message": row["question"], "reference_day": "2026-11-09", "state": {}}
            request = Request(args.url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
            try:
                with urlopen(request, timeout=50) as reply:
                    response = json.load(reply)
                outcome = score(row, response)
            except (HTTPError, URLError, TimeoutError) as error:
                response = {"error": str(error)}
                outcome = "service_error"
            record = dict(row, response=response, outcome=outcome)
            dest.write(json.dumps(record, ensure_ascii=False) + "\n")
            dest.flush()
            counts[outcome] += 1
            print(row["id"], outcome, flush=True)
    print(dict(counts))


if __name__ == "__main__":
    main()
