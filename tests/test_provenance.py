import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from audit import audit
from provenance import audit_provenance

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT/"examples/clean.csv"
CLEAN = ROOT/"examples/features_clean.csv"
LOOKAHEAD = ROOT/"examples/features_lookahead.csv"


def load(path):
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        return list(reader), reader.fieldnames


class ProvenanceTests(unittest.TestCase):
    def run_with(self, feature=None, ledger=None, drop=(), extra=(), extra_ledger=()):
        """Edit the first row of each clean example, then audit the copies."""
        frows, ffields = load(CLEAN)
        lrows, lfields = load(LEDGER)
        frows[0].update(feature or {})
        lrows[0].update(ledger or {})
        frows = [r for i, r in enumerate(frows) if i not in drop] + list(extra)
        lrows += list(extra_ledger)
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for name, rows, fields in (("l.csv", lrows, lfields), ("f.csv", frows, ffields)):
                paths.append(Path(d)/name)
                with paths[-1].open("w", newline="") as f:
                    w = csv.DictWriter(f, fieldnames=fields)
                    w.writeheader()
                    w.writerows(rows)
            return audit_provenance(*paths)

    def codes(self, **kwargs):
        return self.run_with(**kwargs)["finding_counts"]

    def test_clean(self):
        r = audit_provenance(LEDGER, CLEAN)
        self.assertEqual(r["findings"], [])
        self.assertEqual(r["trades_passed"], ["demo-1", "demo-2"])
        self.assertEqual(r["trades_failed"], [])

    def test_lookahead_example(self):
        r = audit_provenance(LEDGER, LOOKAHEAD)
        self.assertEqual(r["finding_counts"], {
            "AVAILABLE_BEFORE_CLOSE": 1, "INCOMPLETE_CANDLE": 2,
            "FUTURE_FEATURE": 1, "ASOF_UNDERSTATED": 1})
        self.assertEqual(r["trades_failed"], ["demo-1", "demo-2"])
        self.assertEqual(r["trades_passed"], [])

    def test_one_second_late(self):
        self.assertEqual(self.codes(feature={"available_at": "2026-01-05T14:35:01Z"}),
                         {"FUTURE_FEATURE": 1, "ASOF_UNDERSTATED": 1})

    def test_incomplete_candle_alone(self):
        self.assertEqual(self.codes(feature={
            "bar_start": "2026-01-05T14:30:01Z", "bar_end": "2026-01-05T14:35:01Z"}),
            {"AVAILABLE_BEFORE_CLOSE": 1, "INCOMPLETE_CANDLE": 1})

    def test_available_before_close(self):
        self.assertEqual(self.codes(feature={"available_at": "2026-01-05T14:34:59Z"}),
                         {"AVAILABLE_BEFORE_CLOSE": 1})

    def test_asof_understated(self):
        self.assertEqual(self.codes(ledger={"data_asof": "2026-01-05T14:34:59Z"}),
                         {"ASOF_UNDERSTATED": 1})

    def test_ledger_asof_after_signal(self):
        # Every feature is on time, so only the ledger's own data_asof is wrong.
        r = self.run_with(ledger={"data_asof": "2026-01-05T14:35:01Z"})
        self.assertEqual(r["finding_counts"], {"FUTURE_DATA": 1})
        self.assertEqual(r["trades_failed"], ["demo-1"])
        self.assertEqual(r["trades_passed"], ["demo-2"])

    def test_future_data_agrees_with_audit(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"ledger.csv"
            text = LEDGER.read_text()
            late = text.replace("long,2026-01-05T14:35:00Z", "long,2026-01-05T14:35:01Z")
            self.assertNotEqual(late, text)
            path.write_text(late)
            self.assertIn("FUTURE_DATA", audit(path)["finding_counts"])
            self.assertIn("FUTURE_DATA", audit_provenance(path, CLEAN)["finding_counts"])

    def test_future_data_without_features_is_failed(self):
        r = self.run_with(ledger={"data_asof": "2026-01-05T14:35:01Z"}, drop=(0, 1))
        self.assertEqual(r["finding_counts"], {"FUTURE_DATA": 1, "MISSING_PROVENANCE": 1})
        self.assertEqual(r["trades_failed"], ["demo-1"])
        self.assertEqual(r["trades_unchecked"], [])
        self.assertEqual(r["trades_passed"], ["demo-2"])

    def test_offsets_are_converted(self):
        self.assertEqual(self.codes(feature={
            "bar_end": "2026-01-05T09:35:00-05:00",
            "available_at": "2026-01-05T09:35:00-05:00"}), {})
        self.assertIn("FUTURE_FEATURE",
                      self.codes(feature={"available_at": "2026-01-05T09:35:00-06:00"}))

    def test_invalid_bar(self):
        self.assertIn("INVALID_BAR", self.codes(feature={
            "bar_start": "2026-01-05T14:35:00Z"}))

    def test_bar_length_is_a_warning(self):
        for seconds in ("60", "3600"):
            with self.subTest(seconds=seconds):
                r = self.run_with(feature={"bar_seconds": seconds})
                self.assertEqual(r["finding_counts"], {"BAR_LENGTH_MISMATCH": 1})
                self.assertIn("demo-1", r["trades_passed"])

    def test_same_feature_on_two_candles(self):
        earlier = dict(load(CLEAN)[0][0], bar_start="2026-01-05T14:25:00Z",
                       bar_end="2026-01-05T14:30:00Z", available_at="2026-01-05T14:30:00Z")
        self.assertEqual(self.codes(extra=[earlier]), {})

    def test_missing_trade_is_not_passed(self):
        r = self.run_with(drop=(2,))
        self.assertEqual(r["finding_counts"], {"MISSING_PROVENANCE": 1})
        self.assertEqual(r["trades_unchecked"], ["demo-2"])
        self.assertEqual(r["trades_passed"], ["demo-1"])
        self.assertEqual(r["trades_failed"], [])

    def test_unknown_trade(self):
        r = self.run_with(extra=[{
            "trade_id": "ghost", "feature": "x", "bar_start": "", "bar_end": "",
            "available_at": "2026-01-05T14:00:00Z", "bar_seconds": ""}])
        self.assertEqual(r["finding_counts"], {"UNKNOWN_TRADE": 1})
        self.assertEqual(r["trades_failed"], [])

    def test_duplicate_feature(self):
        self.assertEqual(self.codes(extra=[load(CLEAN)[0][0]]), {"DUPLICATE_FEATURE": 1})

    def test_repeated_ledger_id(self):
        r = self.run_with(extra_ledger=[load(LEDGER)[0][0]])
        self.assertEqual(r["finding_counts"], {"UNUSABLE_LEDGER_ROW": 2})
        self.assertEqual(r["trades_passed"], ["demo-2"])

    def test_bad_records(self):
        for edit in ({"available_at": "2026-01-05T14:35:00"}, {"available_at": ""},
                     {"bar_end": ""}, {"bar_seconds": "0"}, {"bar_seconds": "nan"},
                     {"feature": ""}, {"bar_start": "", "bar_end": ""}):
            with self.subTest(edit=edit):
                r = self.run_with(feature=edit)
                self.assertEqual(r["finding_counts"], {"INVALID_RECORD": 1})
                self.assertIn("demo-1", r["trades_failed"])

    def test_missing_column(self):
        with self.assertRaises(ValueError):
            audit_provenance(LEDGER, LEDGER)

    def test_exit_codes(self):
        for features, expected in ((CLEAN, 0), (LOOKAHEAD, 1), (LEDGER, 2)):
            with self.subTest(features=features.name):
                done = subprocess.run([sys.executable, str(ROOT/"provenance.py"),
                                       str(LEDGER), str(features)], capture_output=True)
                self.assertEqual(done.returncode, expected)


if __name__ == "__main__":
    unittest.main()
