import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import provenance
from audit import audit

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT/"examples/mixed_ledger.csv"
FEATURES = ROOT/"examples/mixed_features.csv"
CATEGORIES = ("validated", "failed", "unverified")


def load(path):
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        return list(reader), reader.fieldnames


class ScreeningTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.ledger, self.ledger_fields = load(LEDGER)
        self.features, self.feature_fields = load(FEATURES)

    def files(self):
        paths = self.folder/"ledger.csv", self.folder/"features.csv"
        for path, rows, fields in ((paths[0], self.ledger, self.ledger_fields),
                                   (paths[1], self.features, self.feature_fields)):
            with path.open("w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader()
                w.writerows(rows)
        return paths

    def screened(self, **options):
        ledger, features = self.files()
        result = audit(ledger, 1, provenance=features, **options)
        self.assert_adds_up(result)
        return result, result["provenance"]

    def assert_adds_up(self, result):
        """Every ledger row is in one category or excluded, and P&L reconciles."""
        p = result["provenance"]
        counts = p["validated"]["valid_trades"] + sum(
            p[c]["trades"] for c in ("failed", "unverified"))
        self.assertEqual(counts, result["valid_trades"])
        self.assertAlmostEqual(sum(p[c]["net_pnl"] for c in CATEGORIES), result["net_pnl"])
        self.assertEqual(p["reconciliation"]["ledger_rows"],
                         counts + len(p["excluded_by_ledger_checks"]))
        self.assertTrue(p["reconciliation"]["reconciled"])

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT/"audit.py"), *map(str, args)],
                              capture_output=True, text=True)

    def test_mixed_trades(self):
        _, p = self.screened()
        self.assertEqual(p["baseline"]["label"], "ledger-valid P&L before provenance screening")
        self.assertAlmostEqual(p["baseline"]["net_pnl"], 85)
        self.assertEqual(p["validated"]["trade_ids"], ["A", "B", "F"])
        self.assertAlmostEqual(p["validated"]["net_pnl"], 19)
        self.assertEqual((p["validated"]["wins"], p["validated"]["losses"]), (2, 1))
        self.assertAlmostEqual(p["validated"]["without_best_net"], 1)
        self.assertEqual(p["failed"]["trade_reasons"], {
            "C": ["ASOF_UNDERSTATED", "FUTURE_FEATURE", "INCOMPLETE_CANDLE"]})
        self.assertAlmostEqual(p["failed"]["net_pnl"], 58)
        self.assertEqual(p["unverified"]["trade_reasons"], {"D": ["MISSING_PROVENANCE"]})
        self.assertAlmostEqual(p["unverified"]["net_pnl"], 8)

    def test_original_results_are_unchanged(self):
        ledger, features = self.files()
        plain = audit(ledger, 1, bootstrap=1000)
        full = audit(ledger, 1, bootstrap=1000, provenance=features)
        section = full.pop("provenance")
        self.assertEqual(full, plain)
        self.assertNotIn("provenance", plain)
        for key in section["baseline"].keys() - {"label"}:
            self.assertEqual(section["baseline"][key], plain[key])

    def test_ledger_exclusion_is_listed_without_a_total(self):
        _, p = self.screened()
        self.assertEqual(p["excluded_by_ledger_checks"], [{
            "row": 6, "trade_id": "E", "reasons": ["FUTURE_DATA"],
            "provenance_reasons": ["FUTURE_DATA"]}])
        for c in ("failed", "unverified"):
            self.assertNotIn("E", p[c]["trade_reasons"])

    def test_wrong_reported_pnl_is_not_trusted(self):
        self.ledger[0]["reported_net"] = "9999"
        r, p = self.screened()
        self.assertAlmostEqual(r["net_pnl"], 67)
        self.assertEqual(p["excluded_by_ledger_checks"][0], {
            "row": 2, "trade_id": "A", "reasons": ["PNL_MISMATCH"], "provenance_reasons": []})

    def test_every_duplicate_row_is_excluded_and_listed(self):
        self.ledger.append(dict(self.ledger[0]))
        r, p = self.screened()
        rows = {x["row"]: x["reasons"] for x in p["excluded_by_ledger_checks"]}
        self.assertEqual(rows, {2: ["DUPLICATE_ID"], 6: ["FUTURE_DATA"], 8: ["DUPLICATE_ID"]})
        self.assertEqual(p["validated"]["trade_ids"], ["B", "F"])

    def test_malformed_ledger_row_is_listed(self):
        self.ledger[1]["trade_id"] = ""
        _, p = self.screened()
        self.assertIn({"row": 3, "trade_id": "", "reasons": ["INVALID_RECORD"],
                       "provenance_reasons": ["UNUSABLE_LEDGER_ROW"]},
                      p["excluded_by_ledger_checks"])

    def test_no_feature_rows_leaves_nothing_validated(self):
        self.features = []
        _, p = self.screened()
        self.assertEqual(p["validated"]["valid_trades"], 0)
        self.assertIsNone(p["validated"]["win_rate"])
        self.assertEqual(p["unverified"]["trades"], 5)
        self.assertAlmostEqual(p["unverified"]["net_pnl"], 85)

    def test_all_trades_fail_screening(self):
        for row in self.features:
            row["available_at"] = "2026-02-01T00:00:00Z"
        self.features.append(dict(self.features[0], trade_id="D"))
        _, p = self.screened(bootstrap=1000)
        self.assertEqual(p["failed"]["trades"], 5)
        self.assertEqual(p["validated"]["valid_trades"], 0)
        self.assertIsNotNone(p["day_bootstrap"]["baseline"]["mean_net_per_day_interval"])
        self.assertIsNone(p["day_bootstrap"]["validated"]["mean_net_per_day_interval"])

    def test_all_trades_excluded_by_ledger_checks(self):
        for row in self.ledger:
            row["fees"] = "-1"
        r, p = self.screened(bootstrap=1000)
        self.assertEqual(r["valid_trades"], 0)
        self.assertEqual(len(p["excluded_by_ledger_checks"]), 6)
        for side in ("baseline", "validated"):
            self.assertEqual(p["day_bootstrap"][side]["trades"], 0)
            self.assertIsNone(p["day_bootstrap"][side]["mean_net_per_trade_interval"])

    def test_screening_can_remove_winners(self):
        # Losing trades must stay: only the winners in this ledger fail or lack features.
        self.features = [f for f in self.features if f["trade_id"] in "BC"]
        r, p = self.screened()
        self.assertAlmostEqual(r["net_pnl"], 85)
        self.assertEqual(p["validated"]["trade_ids"], ["B"])
        self.assertAlmostEqual(p["validated"]["net_pnl"], -12)
        self.assertEqual((p["failed"]["wins"], p["unverified"]["wins"]), (1, 3))

    def test_screening_can_remove_losers(self):
        self.features[1]["available_at"] = "2026-01-05T16:35:01Z"
        _, p = self.screened()
        self.assertEqual((p["failed"]["wins"], p["failed"]["losses"]), (1, 1))
        self.assertAlmostEqual(p["failed"]["net_pnl"], 46)

    def test_warnings_overlap_and_do_not_move_trades(self):
        self.ledger[3]["exit_time"] = self.ledger[3]["entry_time"]
        _, p = self.screened()
        self.assertEqual(p["with_warnings"]["trade_warnings"], {
            "D": {"category": "unverified", "codes": ["SAME_TIMESTAMP"]},
            "F": {"category": "validated", "codes": ["BAR_LENGTH_MISMATCH"]}})
        self.assertEqual(p["with_warnings"]["trades"], 2)
        self.assertAlmostEqual(p["with_warnings"]["net_pnl"], 21)

    def test_bootstrap_uses_the_same_settings(self):
        settings = dict(bootstrap=1200, confidence=0.9, seed=7, day_timezone="America/New_York")
        r, p = self.screened(**settings)
        baseline, validated = (p["day_bootstrap"][k] for k in ("baseline", "validated"))
        for key in ("resamples", "confidence", "seed", "day_timezone"):
            self.assertEqual(baseline[key], validated[key])
        self.assertEqual((validated["resamples"], validated["confidence"], validated["seed"],
                          validated["day_timezone"]), (1200, 0.9, 7, "America/New_York"))
        self.assertEqual(baseline, r["day_bootstrap"])
        # Days hold different numbers of trades: Jan 5 has two, the others one.
        self.assertEqual((baseline["trades"], baseline["days_with_trades"]), (5, 4))
        self.assertEqual((validated["trades"], validated["days_with_trades"]), (3, 2))
        self.assertAlmostEqual(validated["mean_net_per_trade"], 19/3)
        self.assertAlmostEqual(validated["mean_net_per_day"], 19/2)
        self.assertIn("do not test whether screening improves", p["day_bootstrap"]["note"])

    def test_one_validated_day_gives_no_interval(self):
        self.features = [f for f in self.features if f["trade_id"] in "AB"]
        _, p = self.screened(bootstrap=1000)
        validated = p["day_bootstrap"]["validated"]
        self.assertEqual((validated["trades"], validated["days_with_trades"]), (2, 1))
        self.assertIsNone(validated["mean_net_per_trade_interval"])
        self.assertIsNone(validated["mean_net_per_day_interval"])

    def test_bootstrap_is_optional(self):
        self.assertNotIn("day_bootstrap", self.screened()[1])

    def test_unclassified_trade_is_unverified(self):
        ledger, features = self.files()
        checked = provenance.audit_provenance(ledger, features)
        checked["trades_passed"].remove("A")
        with mock.patch("provenance.audit_provenance", return_value=checked):
            p = audit(ledger, provenance=features)["provenance"]
        self.assertIn("A", p["unverified"]["trade_reasons"])
        self.assertNotIn("A", p["validated"]["trade_ids"])

    def test_changed_ledger_is_rejected(self):
        ledger, features = self.files()
        checked = dict(provenance.audit_provenance(ledger, features), ledger_sha256="other")
        with mock.patch("provenance.audit_provenance", return_value=checked):
            with self.assertRaisesRegex(ValueError, "ledger changed"):
                audit(ledger, provenance=features)

    def test_exit_codes(self):
        def code(*extra):
            ledger, features = self.files()
            return self.run_cli(ledger, *(["--provenance", features] if not extra else extra))
        self.ledger = [r for r in self.ledger if r["trade_id"] in "ABF"]
        self.features = [f for f in self.features if f["trade_id"] in "ABF"]
        self.assertEqual(code().returncode, 0)  # A warning alone is not an error.
        kept = self.features.pop()
        self.assertEqual(code().returncode, 1)  # Unverified.
        self.assertEqual(code("--drop-best", "1").returncode, 0)  # Not requested.
        self.features.append(dict(kept, available_at="2026-02-01T00:00:00Z"))
        self.assertEqual(code().returncode, 1)  # Failed.
        oversized = self.folder/"oversized.csv"
        oversized.write_text(",".join(self.feature_fields) + "\nA," + "x"*200000 + ",,,,\n")
        for bad in (self.folder/"missing.csv", LEDGER, oversized):
            with self.subTest(features=bad.name):
                done = code("--provenance", bad)
                self.assertEqual(done.returncode, 2)
                self.assertIn("Audit failed", done.stderr)
                self.assertEqual(done.stdout, "")

    def test_command_line_matches_python(self):
        done = self.run_cli(LEDGER, "--drop-best", "1", "--bootstrap", "1000",
                            "--provenance", FEATURES)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(json.loads(done.stdout),
                         audit(LEDGER, 1, bootstrap=1000, provenance=FEATURES))


if __name__ == "__main__":
    unittest.main()
