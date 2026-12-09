import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
from ledger import ingest, partition_path, report
from metric_query import CATALOG, query
from stage2 import START, END, CUTOFF, make_export


class MetricQueries(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        make_export(self.root)
        self.db = duckdb.connect()
        self.addCleanup(self.db.close)
        ingest(self.db, self.root)

    def ask(self, metric="cash_net", store="S01", start=START, end=END, cutoff=CUTOFF, **options):
        return query(self.db, store, *map(date.fromisoformat, (start, end, cutoff)), metric, **options)

    def test_week_day_and_evidence_reconcile(self):
        baseline = report(self.db, "S01", START, END, CUTOFF)
        for metric, hand_total in zip(CATALOG, (20000, 17000, 15000)):
            current = self.ask(metric, grain="day", details=True)["current"]
            self.assertEqual(current["cents"], hand_total)
            self.assertEqual(current["cents"], baseline[CATALOG[metric][0]]["cents"])
            self.assertEqual(len(current["days"]), 7)
            for row in current["days"]:
                self.assertEqual(row["cents"], sum(e["signed_cents"] for e in current["entries"]
                                                  if e["bucket"] == row["day"]))
            self.assertEqual(sum(row["cents"] for row in current["days"]), hand_total)

    def test_refund_attribution(self):
        cash = self.ask(details=True)["current"]["entries"]
        order = self.ask("order_net", details=True)["current"]["entries"]
        self.assertEqual([(e["event_id"], e["bucket"]) for e in cash],
                         [("B", "2026-11-03"), ("R1", "2026-11-05")])
        self.assertEqual([(e["event_id"], e["event_day"], e["bucket"]) for e in order],
                         [("B", "2026-11-03", "2026-11-03"), ("R2", "2026-11-10", "2026-11-03")])

    def test_week_comparison(self):
        result = self.ask(start=END, end=CUTOFF, compare=True)
        c = result["comparison"]
        self.assertEqual((result["current"]["cents"], c["previous"]["cents"], c["delta_cents"],
                          c["change_percent"]), (-5000, 17000, -22000, "-129.41"))
        self.assertEqual(c["previous"]["cutoff_exclusive"], END)

    def test_same_observation_lag(self):
        c = self.ask("order_net", start=END, end=CUTOFF, compare=True)["comparison"]
        self.assertEqual(c["previous"]["cents"], 20000)
        self.assertEqual(c["delta_cents"], -20000)

    def test_store_isolation_and_zero_denominator(self):
        r = self.ask(store="S02", start=END, end=CUTOFF, compare=True, details=True)
        self.assertEqual(r["current"]["entries"], [])
        self.assertEqual(r["comparison"]["delta_cents"], 0)
        self.assertIsNone(r["comparison"]["change_percent"])

    def test_missing_prior_period(self):
        r = self.ask(compare=True)
        self.assertEqual(r["current"]["cents"], 17000)
        self.assertIsNone(r["comparison"]["delta_cents"])
        self.assertTrue(r["comparison"]["previous"]["gaps"])

    def test_gap_localization(self):
        partition_path(self.root, "S01", "2026-11-04", "refunds").unlink()
        ingest(self.db, self.root)
        cash = self.ask(grain="day", details=True)["current"]
        self.assertIsNone(cash["cents"])
        self.assertIsNone(cash["entries"])
        self.assertEqual([r["cents"] for r in cash["days"]], [0, 20000, None, -3000, 0, 0, 0])
        cohort = self.ask("order_net", grain="day")["current"]
        self.assertEqual([r["cents"] for r in cohort["days"]], [None, None, None, 0, 0, 0, 0])
        self.assertEqual(self.ask("paid")["current"]["cents"], 20000)

    def test_invalid_arguments(self):
        for kwargs in (dict(store="unknown"), dict(metric="unknown"), dict(grain="minute"),
                       dict(end=START), dict(cutoff=START)):
            with self.assertRaises(ValueError):
                self.ask(**kwargs)
