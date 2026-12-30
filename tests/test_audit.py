import csv
import tempfile
import unittest
from pathlib import Path
from audit import audit

ROOT = Path(__file__).resolve().parents[1]
class AuditTests(unittest.TestCase):
    def changed(self, edits, duplicate=False):
        with (ROOT/"examples/clean.csv").open() as f:
            r = csv.DictReader(f)
            rows, fields = list(r), r.fieldnames
        rows[0].update(edits)
        if duplicate: rows.append(rows[0].copy())
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"synthetic.csv"
            with p.open("w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader(); w.writerows(rows)
            return audit(p, 1)
    def test_clean(self):
        r = audit(ROOT/"examples/clean.csv", 1)
        self.assertEqual(r["valid_trades"], 2)
        self.assertEqual(r["findings"], [])
        self.assertAlmostEqual(r["net_pnl"], 5)
        self.assertAlmostEqual(r["double_fee_net"], 1)
        self.assertAlmostEqual(r["without_best_net"], -12)
        self.assertAlmostEqual(r["closed_trade_drawdown"], 12)
        self.assertAlmostEqual(r["net_r"], .5)
    def test_future(self):
        self.assertIn("FUTURE_DATA", self.changed({"data_asof":"2026-01-05T14:36:00Z"})["finding_counts"])
    def test_entry(self):
        self.assertIn("EARLY_ENTRY", self.changed({"signal_time":"2026-01-05T14:37:00Z"})["finding_counts"])
    def test_wrong_pnl(self):
        self.assertIn("PNL_MISMATCH", self.changed({"reported_net":"999"})["finding_counts"])
    def test_duplicates(self):
        self.assertEqual(self.changed({}, True)["valid_trades"], 1)
    def test_optimistic(self):
        self.assertIn("OPTIMISTIC_FILL",self.changed({"entry_ask":"101"})["finding_counts"])
    def test_naive_timestamp(self):
        self.assertIn("INVALID_RECORD",self.changed({"signal_time":"2026-01-05T14:35:00"})["finding_counts"])
    def test_nan(self):
        self.assertIn("INVALID_RECORD",self.changed({"entry_price":"nan"})["finding_counts"])
    def test_negative_fees(self):
        self.assertIn("INVALID_RECORD",self.changed({"fees":"-1"})["finding_counts"])
    def test_crossed(self):
        self.assertIn("CROSSED_QUOTE",self.changed({"entry_bid":"101"})["finding_counts"])

if __name__ == "__main__":
    unittest.main()
