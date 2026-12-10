import json
from pathlib import Path
import unittest
from eval_dialogs import score


class DialogEvaluation(unittest.TestCase):
    def test_cases_are_distinct_multiturn_and_have_expectations(self):
        data=json.loads(Path(__file__).with_name("dialog-cases-v1.json").read_text(encoding="utf-8"))
        self.assertEqual(len(data["cases"]),12)
        self.assertEqual(len({c["id"] for c in data["cases"]}),12)
        self.assertTrue(all(len(c["turns"])>=2 for c in data["cases"]))
        self.assertTrue(all(t["expected"]["status"] in {"answer","clarify","unsupported"}
                            for c in data["cases"] for t in c["turns"]))

    def test_amount_alone_is_not_success(self):
        expected=dict(status="answer",metric="order_net",store="S01",cents=15000,entry_ids=["B","R2"])
        response=dict(status="answer",state={},result=dict(metric="order_net",store="S01",
                      current=dict(cents=15000,entries=[dict(event_id="B"),dict(event_id="R1")])))
        self.assertEqual(score(expected,response),"wrong_entries")
        response["result"]["current"]["entries"][1]["event_id"]="R2"
        self.assertEqual(score(expected,response),"correct")
        response["result"]["store"]="S02"
        self.assertEqual(score(expected,response),"wrong_scope_or_metric")

    def test_guess_and_overasking_are_separate(self):
        self.assertEqual(score({"status":"clarify"},{"status":"answer"}),"guessed_metric")
        self.assertEqual(score({"status":"answer"},{"status":"clarify"}),"unneeded_clarification")
        self.assertEqual(score({"status":"clarify"},{"status":"clarify"}),"clarified_needs_wording_review")
