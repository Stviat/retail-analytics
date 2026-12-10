from datetime import date
import unittest
from unittest.mock import patch
from refund_evidence import cash_period_conflict
from retail_chat import Decision, Turn, respond


class RefundPeriod(unittest.TestCase):
    reference=date(2026,11,9)
    fields={"store":"S01","start":"2026-11-02","end":"2026-11-09","metric":"cash_net"}

    def say(self,text,state=None,**updates):
        return respond(Turn(message=text,reference_day=self.reference,state=state or {}),"missing.duckdb",
                       lambda turn:Decision(action="update",**updates))

    def test_conflicting_cash_weeks_never_open_database(self):
        for text in ("S01上周只看收退发生在那周的现金净流量，旧订单本周退款也要扣。",
                     "上周收款减这周发生的退款，按实际收退算。",
                     "看上周现金净收，扣本周退费。"):
            with self.subTest(text=text),patch("retail_chat.duckdb.connect",side_effect=AssertionError("must not query")):
                result=self.say(text,**self.fields,refund_basis="refund_day",metric_evidence=text)
                self.assertEqual(result["status"],"clarify")
                self.assertIsNone(result["result"])
                self.assertTrue(result["state"].refund_period_pending)
                self.assertIsNone(result["state"].start)
                self.assertIn("cash_flow_refund_period_conflict",result["trace"]["guard_reasons"])

    def test_rejection_is_scoped_not_any_two_time_words(self):
        for text in ("上周收款扣上周退款", "上周收款，不扣本周退款", "上周收款减上周退款，本周订单不算",
                     "分别比较上周和本周退款", "上周收款扣上周退款，去年订单也按退钱时间算"):
            self.assertIsNone(cash_period_conflict(text,date(2026,11,2),date(2026,11,9),self.reference))

    def test_store_only_followup_does_not_clear_pending_dates(self):
        text="上周收款扣本周退款，按实际收退算"
        first=self.say(text,**self.fields,refund_basis="refund_day",metric_evidence=text)
        with patch("retail_chat.duckdb.connect",side_effect=AssertionError("must not query")):
            next_turn=self.say("换S02",state=first["state"],store="S02")
        self.assertEqual(next_turn["status"],"clarify")
        self.assertTrue(next_turn["state"].refund_period_pending)
        self.assertEqual(next_turn["state"].store,"S02")

    def test_order_cohort_later_refunds_are_not_cash_conflict(self):
        text="上周支付订单扣本周退款，按原支付订单归集"
        # Stop at a missing store: verify effective basis without needing a DB.
        result=self.say(text,start="2026-11-02",end="2026-11-09",metric="order_net",
                        refund_basis="payment_order",metric_evidence="按原支付订单归集")
        self.assertFalse(result["state"].refund_period_pending)
        self.assertEqual(result["state"].metric,"order_net")
