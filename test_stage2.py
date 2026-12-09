import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
from ledger import METRICS, ingest, partition_path, report
from stage2 import CUTOFF, END, PAYMENTS, REFUNDS, START, make_export


class Reconciliation(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = duckdb.connect()
        self.addCleanup(self.db.close)

    def load(self, payments=PAYMENTS, refunds=REFUNDS):
        make_export(self.root, payments, refunds)
        ingest(self.db, self.root)

    def result(self, store="S01", cutoff=CUTOFF):
        return report(self.db, store, START, END, cutoff)

    def values(self, **kwargs):
        return [v["cents"] for v in self.result(**kwargs).values()]

    def path(self, day, kind):
        return partition_path(self.root, "S01", day, kind)

    def test_hand_calculation_and_store_isolation(self):
        self.load()
        self.assertEqual(self.values(), [20000, 17000, 15000])
        self.assertEqual(self.values(store="S02"), [0, 0, 0])

    def test_missing_empty_and_repeated_import(self):
        self.load()
        path = self.path("2026-11-04", "refunds")
        content = path.read_bytes()
        path.unlink()
        ingest(self.db, self.root)
        self.assertEqual(self.values(), [20000, None, None])
        self.assertEqual(self.result()[METRICS[1]]["gaps"], [("S01", "2026-11-04", "refunds", "缺少文件")])
        self.assertEqual(self.values(store="S02"), [0, 0, 0])
        path.write_bytes(content)
        for _ in range(2):
            ingest(self.db, self.root)
            self.assertEqual(self.values(), [20000, 17000, 15000])

    def test_missing_manifest(self):
        self.load()
        path = self.root / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest["batches"] = [b for b in manifest["batches"] if
                                (b["store"], b["day"], b["kind"]) != ("S01", START, "payments")]
        path.write_text(json.dumps(manifest))
        ingest(self.db, self.root)
        self.assertEqual(self.values(), [None, None, None])
        self.assertEqual(self.result()[METRICS[0]]["gaps"][0][-1], "缺少来源清单")

    def test_duplicate_replaces_same_value(self):
        self.load(refunds=[("2026-11-05", "X", "A", 1500), ("2026-11-05", "Y", "A", 1500)])
        path = self.path("2026-11-05", "refunds")
        path.write_text(path.read_text().replace(",Y,", ",X,"))
        ingest(self.db, self.root)
        self.assertEqual(self.values(), [20000, None, None])
        reason = self.result()[METRICS[1]]["gaps"][0][-1]
        self.assertIn("重复业务键", reason)
        self.assertIn("缺少业务键", reason)

    def test_late_file_and_cutoff(self):
        self.load()
        path = self.path("2026-11-10", "refunds")
        content = path.read_bytes()
        path.unlink()
        ingest(self.db, self.root)
        self.assertEqual(self.values(), [20000, 17000, None])
        self.assertEqual(self.values(cutoff="2026-11-10"), [20000, 17000, 20000])
        path.write_bytes(content)
        ingest(self.db, self.root)
        self.assertEqual(self.values(), [20000, 17000, 15000])

    def test_amount_mismatch(self):
        self.load()
        path = self.path("2026-11-03", "payments")
        path.write_text(path.read_text().replace("20000", "19999"))
        ingest(self.db, self.root)
        self.assertEqual(self.values(), [None, None, None])
        self.assertIn("金额不符", self.result()[METRICS[0]]["gaps"][0][-1])

    def test_changed_next_week(self):
        self.load(refunds=[REFUNDS[0], ("2026-11-10", "R2", "B", 6000)])
        self.assertEqual(self.values(), [20000, 17000, 14000])

    def test_split_refund(self):
        self.load(refunds=[REFUNDS[0], ("2026-11-10", "R2", "B", 2000),
                           ("2026-11-11", "R3", "B", 3000)])
        self.assertEqual(self.values(), [20000, 17000, 15000])

    def test_period_boundaries(self):
        self.load(payments=[(START, "C", "C", 100), (END, "D", "D", 500)], refunds=[])
        self.assertEqual(self.values(), [100, 100, 100])
        with self.assertRaises(ValueError):
            self.result(cutoff="2026-11-08")

    def test_rollback_on_invalid_manifest(self):
        self.load()
        path = self.root / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest["batches"].append(manifest["batches"][0])
        path.write_text(json.dumps(manifest))
        with self.assertRaises(duckdb.ConstraintException):
            ingest(self.db, self.root)
        self.assertEqual(self.values(), [20000, 17000, 15000])

    def test_duplicate_across_dates(self):
        self.load(refunds=[REFUNDS[0], ("2026-11-10", "R1", "A", 500)])
        self.assertEqual(self.values(), [20000, None, None])
        self.assertEqual(self.result()[METRICS[1]]["gaps"][0][-1], "跨日重复业务键")
