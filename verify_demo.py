"""Check the example week and its transaction attribution over the running HTTP API."""
import argparse
import json
from urllib.parse import urlencode
from urllib.request import urlopen


def verify(base_url):
    examples = [
        ("cash_net", 17000, ("R1", "A", "2026-11-05", "2026-11-05", -3000)),
        ("order_net", 15000, ("R2", "B", "2026-11-10", "2026-11-03", -5000)),
    ]
    for metric, cents, refund in examples:
        params = dict(store="S01", start="2026-11-02", end="2026-11-09",
                      cutoff="2026-11-16", metric=metric, details="true")
        with urlopen(base_url.rstrip("/") + "/query?" + urlencode(params), timeout=10) as reply:
            data = json.load(reply)
        current = data["current"]
        entries = [(e["event_id"], e["order_id"], e["event_day"], e["bucket"], e["signed_cents"])
                   for e in current["entries"] or []]
        payment = ("B", "B", "2026-11-03", "2026-11-03", 20000)
        if (not current["complete"] or current["gaps"] or current["cents"] != cents
                or sorted(entries) != sorted([payment, refund])):
            raise ValueError(f"{metric} 的金额或交易归属与手算样例不符")
        print(f"{metric}: {cents / 100:.2f} 元，退款 {refund[0]} 属于订单 {refund[1]}，"
              f"发生日 {refund[2]}，计入日 {refund[3]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    verify(parser.parse_args().base_url)
