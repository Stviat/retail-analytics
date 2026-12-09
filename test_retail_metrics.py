import sqlite3
import unittest
from retail_metrics import PAYMENTS, REFUNDS, calculate


class RetailMetrics(unittest.TestCase):
    def test_cross_week(self):
        self.assertEqual(calculate(PAYMENTS, REFUNDS), (20000, 17000, 15000))

    def test_change_next_weeks_refund(self):
        refunds = [REFUNDS[0], ("R2", "B", "2026-11-10", 6000)]
        self.assertEqual(calculate(PAYMENTS, refunds), (20000, 17000, 14000))

    def test_split_partial_refund(self):
        refunds = [REFUNDS[0], ("R2", "B", "2026-11-10", 2000), ("R3", "B", "2026-11-11", 3000)]
        self.assertEqual(calculate(PAYMENTS, refunds), (20000, 17000, 15000))

    def test_exclusive_snapshot(self):
        self.assertEqual(calculate(PAYMENTS, REFUNDS, as_of="2026-11-10"), (20000, 17000, 20000))

    def test_week_boundaries(self):
        payments = [("C", "2026-11-02", 100), ("D", "2026-11-09", 500)]
        self.assertEqual(calculate(payments, []), (100, 100, 100))

    def test_duplicate_event(self):
        with self.assertRaises(sqlite3.IntegrityError):
            calculate(PAYMENTS, REFUNDS + [REFUNDS[0]])

    def test_incomplete_period(self):
        with self.assertRaises(ValueError):
            calculate(PAYMENTS, REFUNDS, as_of="2026-11-08")
