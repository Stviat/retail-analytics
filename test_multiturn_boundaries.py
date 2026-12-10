"""Offline state transitions and ledger invariants; injected decisions are not model scores."""
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import duckdb
from ledger import ingest, partition_path
from metric_query import query
from retail_chat import Decision, Turn, respond
from stage2 import make_export


class Boundaries(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)/"data"
        self.db = Path(temp.name)/"retail.duckdb"
        self.payments = [("2028-02-28","A","A",10000),("2028-02-29","B","B",20000),
                         ("2028-03-01","C","C",5000)]
        self.refunds = [("2028-02-29","R1","A",3000),("2028-03-01","R2","B",2000),
                        ("2028-03-02","R3","B",5000)]
        make_export(self.root, self.payments, self.refunds, data_start="2028-02-28", data_end="2028-03-04")
        self.load()

    def load(self):
        with duckdb.connect(str(self.db)) as db:
            ingest(db, self.root)

    def ask(self, metric, cutoff="2028-03-03", **options):
        with duckdb.connect(str(self.db), read_only=True) as db:
            return query(db,"S01",date(2028,2,29),date(2028,3,2),date.fromisoformat(cutoff),
                         metric,details=True,grain="day",**options)["current"]

    def say(self, text, decision, state=None):
        return respond(Turn(message=text,reference_day=date(2028,3,4),state=state or {}), self.db,
                       lambda turn: Decision.model_validate({"action":"update",**decision}))

    def test_month_leap_day_partial_refunds_and_cutoff(self):
        for metric, total, ids in [("paid",25000,{"B","C"}),
                                   ("cash_net",20000,{"B","C","R1","R2"}),
                                   ("order_net",18000,{"B","C","R2","R3"})]:
            result = self.ask(metric)
            self.assertEqual(result["cents"],total)
            self.assertEqual({r["event_id"] for r in result["entries"]},ids)
            self.assertEqual(sum(r["signed_cents"] for r in result["entries"]),total)
            self.assertEqual(sum(r["cents"] for r in result["days"]),total)
        before = self.ask("order_net",cutoff="2028-03-02")
        self.assertEqual(before["cents"],23000)
        entries = {r["event_id"]:r for r in self.ask("order_net")["entries"]}
        self.assertEqual((entries["R3"]["event_day"],entries["R3"]["bucket"]),("2028-03-02","2028-02-29"))

    def test_missing_batch_not_zero_and_paid_unaffected(self):
        path=partition_path(self.root,"S01","2028-03-03","refunds")
        empty=path.read_bytes()
        path.unlink()
        self.load()
        missing=self.ask("order_net",cutoff="2028-03-04")
        self.assertFalse(missing["complete"])
        self.assertIsNone(missing["cents"])
        self.assertIsNone(missing["entries"])
        self.assertEqual(self.ask("paid",cutoff="2028-03-04")["cents"],25000)
        path.write_bytes(empty)
        self.load()
        self.assertEqual(self.ask("order_net",cutoff="2028-03-04")["cents"],18000)

    def test_duplicate_ingestion_is_idempotent(self):
        self.load()
        self.load()
        result=self.ask("order_net")
        self.assertEqual(result["cents"],18000)
        self.assertEqual(len(result["entries"]),4)

    def test_cross_day_duplicate_event_blocks_result(self):
        import json
        manifest=self.root/"manifest.json"
        data=json.loads(manifest.read_text())
        target=partition_path(self.root,"S01","2028-03-03","refunds")
        target.write_text("store,day,event_id,order_id,cents\nS01,2028-03-03,R2,B,2000\n",encoding="utf-8")
        batch=next(b for b in data["batches"] if b["store"]=="S01" and b["day"]=="2028-03-03" and b["kind"]=="refunds")
        batch.update(ids=["R2"],cents=2000)
        manifest.write_text(json.dumps(data),encoding="utf-8")
        self.load()
        result=self.ask("order_net",cutoff="2028-03-04")
        self.assertIsNone(result["cents"])
        self.assertTrue(any("重复" in gap["reason"] for gap in result["gaps"]))

    def test_multiturn_changes_preserve_only_unchanged_fields(self):
        fields=dict(store="S01",start="2028-02-29",end="2028-03-02",cutoff="2028-03-03")
        first=self.say("S01这段销售扣退款",dict(**fields,metric="order_net",refund_basis="unspecified"))
        self.assertEqual(first["status"],"clarify")
        self.assertTrue(first["trace"]["model_selection_blocked"])
        second=self.say("后者",{},first["state"])
        self.assertEqual(second["result"]["current"]["cents"],18000)
        self.assertEqual(second["trace"]["decision_source"],"context_rule")
        store=self.say("换S02",dict(store="S02"),second["state"])
        self.assertEqual(store["result"]["current"]["cents"],0)
        self.assertEqual(store["state"].metric,"order_net")
        dates=self.say("改看3月1日到3月2日",dict(start="2028-03-01",end="2028-03-03"),second["state"])
        self.assertEqual(dates["result"]["current"]["cents"],5000)
        denied=self.say("不是这个口径，先不要算",dict(metric=None,action="clarify",question="请说明口径"),second["state"])
        self.assertEqual(denied["status"],"clarify")
        self.assertIsNone(denied["result"])
        self.assertEqual(denied["state"].store,"S01")

    def test_relative_answer_needs_actual_question(self):
        model=Mock(side_effect=AssertionError("must not call model"))
        result=respond(Turn(message="后者",reference_day=date(2028,3,4)),self.db,model)
        self.assertEqual(result["status"],"clarify")
        self.assertIn("ordinal_without_pending_question",result["trace"]["guard_reasons"])
        self.assertIsNone(result["result"])
        model.assert_not_called()

    def test_trace_distinguishes_proposal_and_enforcement(self):
        result=self.say("销售扣退款",dict(store="S01",start="2028-02-29",end="2028-03-02",
                                          metric="order_net",metric_evidence="原订单"))
        trace=result["trace"]
        self.assertEqual(trace["proposed"]["metric"],"order_net")
        self.assertIsNone(trace["effective_metric"])
        self.assertFalse(trace["evidence_is_original_substring"])
        self.assertTrue(trace["model_selection_blocked"])
        self.assertEqual(trace["decision_source"],"injected")
        self.assertIsNone(trace["cost"])
        self.assertIsNone(trace["query_seconds"])
        self.assertEqual(len(trace["prompt_sha256"]),64)

    def test_sample_generator_rejects_silent_event_loss(self):
        with TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError,"事件日期"):
                make_export(Path(temp),self.payments,self.refunds)

    def test_live_failure_unscoped_deduction_is_not_refund_day(self):
        result=self.say("S01上周收的钱扣掉退款，给我看看。",dict(store="S01",start="2028-02-29",end="2028-03-02",
                         metric="cash_net",refund_basis="refund_day",metric_evidence="收的钱扣掉退款"))
        self.assertEqual(result["status"],"clarify")
        self.assertIsNone(result["state"].metric)
        self.assertIn("deduction_does_not_specify_refund_timing",result["trace"]["guard_reasons"])

    def test_live_failure_paraphrased_quote_requires_explicit_source_timing(self):
        result=self.say("S01上周实际收到的钱减上周实际退回的钱。",dict(store="S01",start="2028-02-29",end="2028-03-02",
                         metric="cash_net",refund_basis="refund_day",metric_evidence="实际收到的钱减实际退回的钱"))
        self.assertEqual(result["status"],"answer")
        self.assertFalse(result["trace"]["evidence_is_original_substring"])
        self.assertEqual(result["trace"]["recovered_refund_day_evidence"],"上周实际退回的钱")
        from refund_evidence import refund_day_span,unscoped_deduction
        self.assertIsNone(refund_day_span("不要按上周实际退回的钱算"))
        self.assertFalse(unscoped_deduction("上周支付的订单扣退款"))
        self.assertFalse(unscoped_deduction("这段时间实际收的钱减同一周真正退回的钱"))
