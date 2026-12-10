import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import duckdb
from fastapi import HTTPException
from retail_chat import Decision, Turn, infer, respond
from ledger import ingest, partition_path
from stage2 import make_export


class ModelTurns(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "data"
        self.db = Path(temp.name) / "shop.duckdb"
        make_export(self.root)
        self.load()

    def load(self):
        with duckdb.connect(str(self.db)) as db:
            ingest(db, self.root)

    def turn(self, message, patch, state=None):
        turn = Turn(message=message, reference_day=date(2026,11,9), state=state or {})
        return respond(turn, self.db, lambda t: Decision.model_validate({"action":"update", **patch}))

    def test_clarification_then_switch(self):
        first = self.turn("S01上周卖了多少钱", dict(store="S01",start="2026-11-02",end="2026-11-09"))
        self.assertEqual(first["status"], "clarify")
        second = self.turn("按实际收退算", dict(metric="cash_net",refund_basis="refund_day",metric_evidence="实际收退"), first["state"])
        self.assertEqual(second["result"]["current"]["cents"], 17000)
        third = self.turn("看原订单净额", dict(metric="order_net",refund_basis="payment_order",metric_evidence="原订单净额"), second["state"])
        self.assertEqual(third["result"]["current"]["cents"], 15000)

    def test_unspecified_basis_clears_prior_metric_then_resolves(self):
        prev = dict(store="S01", start="2026-11-02", end="2026-11-09", metric="paid")
        first = self.turn("改成扣退费后的", dict(metric="cash_net", metric_evidence="扣退费",
                                               refund_basis="unspecified"), prev)
        self.assertEqual(first["status"], "clarify")
        self.assertIn("实际退回", first["message"])
        self.assertIsNone(first["state"].metric)
        self.assertTrue(first["state"].refund_basis_pending)
        for text, basis, cents in [("前者", "refund_day", 17000), ("后者", "payment_order", 15000)]:
            with self.subTest(text=text):
                reply = self.turn(text, dict(refund_basis=basis, metric_evidence=text), first["state"])
                self.assertFalse(reply["state"].refund_basis_pending)
                self.assertEqual(reply["result"]["current"]["cents"], cents)

    def test_net_metric_without_grounded_basis_stays_pending(self):
        for extra in [{}, {"refund_basis": "payment_order", "metric_evidence": "原订单"}]:
            fields = dict(store="S01", start="2026-11-02", end="2026-11-09",
                          metric="order_net", metric_evidence="扣退款")
            reply = self.turn("销售扣退款", dict(fields, **extra))
            self.assertIsNone(reply["state"].metric)
            self.assertTrue(reply["state"].refund_basis_pending)

    def test_direct_and_missing(self):
        fields = dict(store="S01",start="2026-11-02",end="2026-11-09",metric="paid",metric_evidence="实付")
        self.assertEqual(self.turn("S01上周实付", fields)["result"]["current"]["cents"],20000)
        partition_path(self.root,"S01","2026-11-03","payments").unlink()
        self.load()
        self.assertEqual(self.turn("S01上周实付", fields)["status"],"incomplete")

    def test_unsupported_and_unfounded(self):
        self.assertEqual(self.turn("库存",dict(action="unsupported"))["status"],"unsupported")
        result=self.turn("卖了多少",dict(store="S01",start="2026-11-02",end="2026-11-09",
                                        metric="paid",metric_evidence="实付"))
        self.assertEqual(result["status"],"clarify")

    def test_model_transport(self):
        from io import BytesIO
        turn=Turn(message="S01上周卖了多少",reference_day=date(2026,11,9))
        body={"choices":[{"finish_reason":"stop","message":{"content":'{"action":"update","store":"S01"}'}}]}
        with patch("retail_chat.api_key",return_value="fixture"), patch("retail_chat.urlopen",return_value=BytesIO(json.dumps(body).encode())) as send:
            self.assertEqual(infer(turn).store,"S01")
            request=send.call_args.args[0]
            self.assertEqual(request.full_url,"https://api.deepseek.com/chat/completions")
            self.assertEqual(json.loads(request.data)["model"],"deepseek-flash")
        with patch("retail_chat.api_key", return_value=""):
            with self.assertRaises(HTTPException) as error:
                infer(turn)
            self.assertEqual(error.exception.status_code,503)

    def test_schema_recovery_is_bounded_and_counts_usage(self):
        from io import BytesIO
        def response(content):
            return BytesIO(json.dumps({"usage":{"total_tokens":10},"choices":[
                {"finish_reason":"stop","message":{"content":json.dumps(content)}}]}).encode())
        invalid={"action":"update","exclude_refunds":True}
        valid={"action":"update","metric":"paid","refund_basis":"exclude_refunds","metric_evidence":"不扣退款"}
        turn=Turn(message="S01上周不扣退款",reference_day=date(2026,11,9))
        usage={}
        with patch("retail_chat.api_key",return_value="fixture"), patch("retail_chat.urlopen",
                   side_effect=[response(invalid),response(valid)]) as send:
            self.assertEqual(infer(turn,usage=usage).metric,"paid")
            self.assertEqual(send.call_count,2)
            repair=json.loads(send.call_args.args[0].data)["messages"][-1]["content"]
            self.assertIn("extra_forbidden",repair)
            self.assertNotIn("fixture",repair)
        self.assertEqual(usage,{"api_calls":2,"total_tokens":20,"schema_repair_calls":1})
        with patch("retail_chat.api_key",return_value="fixture"), patch("retail_chat.urlopen",
                   side_effect=[response(invalid),response(invalid)]) as send:
            with self.assertRaises(HTTPException) as error:infer(turn)
            self.assertEqual(send.call_count,2)
            self.assertEqual(error.exception.model_diagnostics["code"],"model_schema")
            self.assertNotIn("input",error.exception.model_diagnostics["fields"][0])
