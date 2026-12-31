"""Missing data, malformed rows, repeated IDs, and failed or unverified trades.

Each case is checked in audit.py or provenance.py and, where the page shows it, in the page's report.
All rows are made up.
"""
import contextlib
import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"web"))

import adapter
from audit import REQUIRED, audit
from audit import main as audit_main
from provenance import audit_provenance

TRADE = {"trade_id": "a", "symbol": "SYNTH", "side": "long", "data_asof": "2026-01-05T14:35:00Z",
         "signal_time": "2026-01-05T14:35:00Z", "entry_time": "2026-01-05T14:36:00Z",
         "exit_time": "2026-01-05T15:00:00Z", "entry_price": "100", "exit_price": "101", "quantity": "1",
         "multiplier": "10", "fees": "2"}  # Makes 8.
FEATURE = {"trade_id": "a", "feature": "close_5m", "available_at": "2026-01-05T14:35:00Z",
           "bar_start": "2026-01-05T14:30:00Z", "bar_end": "2026-01-05T14:35:00Z"}
LATE = {"available_at": "2026-01-05T14:36:00Z"}


def table(base, changes):
    """Header and rows as lists of text, one row per dict of changes."""
    return [list(base), *([{**base, **change}[k] for k in base] for change in changes)]


class BadInputTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, rows, name="trades.csv"):
        path = self.folder/name
        with path.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows(rows)
        return path

    def trades(self, *changes):
        return self.write(table(TRADE, changes))

    def features(self, *changes):
        return self.write(table(FEATURE, changes), "features.csv")

    def found(self, result):
        return [(f["row"], f["code"]) for f in result["findings"]]

    def program(self, name, *paths):
        return subprocess.run([sys.executable, str(ROOT/name), *map(str, paths)], capture_output=True, text=True)

    # ---- Missing data ----

    def test_each_empty_required_field_leaves_out_only_its_own_row(self):
        for field in sorted(REQUIRED):
            with self.subTest(field=field):
                r = audit(self.trades({"trade_id": "broken", field: ""}, {}))
                self.assertEqual(self.found(r), [(2, "INVALID_RECORD")])
                self.assertEqual((r["valid_trades"], r["net_pnl"]), (1, 8))

    def test_each_missing_required_column_stops_the_audit(self):
        rows = table(TRADE, [{}])
        for i, field in enumerate(TRADE):
            with self.subTest(field=field):
                path = self.write([row[:i] + row[i+1:] for row in rows])
                with self.assertRaisesRegex(ValueError, field):
                    audit(path)

    def test_repeated_column_stops_the_audit(self):
        with self.assertRaisesRegex(ValueError, "repeated headers"):
            audit(self.write([row + row[-1:] for row in table(TRADE, [{}])]))

    def test_repeated_columns_are_named_in_the_message(self):
        start = "missing required columns or repeated headers: "
        rows = table(TRADE, [{}])
        for name, changed, end in (
                ("one", [row + row[-1:] for row in rows], "'fees' (repeated)"),
                ("two", [row + row[:1] + row[-1:] for row in rows], "'trade_id' (repeated), 'fees' (repeated)"),
                ("no name", [row + ["", ""] for row in rows], "'' (repeated)"),
                ("and one missing", [row[1:] + row[-1:] for row in rows], "trade_id, 'fees' (repeated)")):
            with self.subTest(name=name):
                done = self.program("audit.py", self.write(changed))
                self.assertEqual((done.returncode, done.stdout), (2, ""))
                self.assertEqual(done.stderr.strip(), "Audit failed: " + start + end)

    def test_provenance_names_repeated_columns(self):
        trades, features = self.trades({}), self.features({})
        repeated = [row + row[:1] for row in table(FEATURE, [{}])]
        ledger = [row + row[:1] for row in table(TRADE, [{}])]
        for name, paths, bad in (("ledger", (self.write(ledger, "l.csv"), features), 0),
                                 ("features", (trades, self.write(repeated, "f.csv")), 1)):
            with self.subTest(name=name):
                done = self.program("provenance.py", *paths)
                self.assertEqual((done.returncode, done.stdout), (2, ""))
                self.assertTrue(done.stderr.strip().endswith(
                    f"{paths[bad]}: missing required columns or repeated headers: 'trade_id' (repeated)"), done.stderr)

    def test_missing_quotes_and_risk_are_not_errors(self):
        extra = {"reported_net": "", "initial_risk": "", "entry_bid": "", "entry_ask": "", "exit_bid": "", "exit_ask": ""}
        r = audit(self.write(table({**TRADE, **extra}, [{}, {"trade_id": "b", "exit_bid": "101"}])))
        self.assertEqual(self.found(r), [(3, "INCOMPLETE_QUOTE")])
        self.assertEqual((r["valid_trades"], r["trades_with_risk"], r["net_r"]), (2, 0, None))

    # ---- Malformed rows ----

    def test_rows_with_too_few_or_too_many_fields(self):
        head, good = table(TRADE, [{}])
        r = audit(self.write([head, ["short", *good[1:5]], ["long", *good[1:], "extra"], good]))
        self.assertEqual(self.found(r), [(2, "INVALID_RECORD"), (3, "INVALID_RECORD")])
        self.assertEqual((r["valid_trades"], r["net_pnl"]), (1, 8))

    def test_unusable_values(self):
        for change in ({"side": "buy"}, {"quantity": "0"}, {"quantity": "-1"}, {"multiplier": "0"},
                       {"entry_price": "1,000"}, {"exit_price": "inf"}, {"fees": "nan"}, {"exit_price": "1e308", "quantity": "1e10"},
                       {"exit_time": "2026-02-30T15:00:00Z"}, {"entry_time": "2026-01-05 14:36"}):
            with self.subTest(change=change):
                r = audit(self.trades(change))
                self.assertEqual((self.found(r), r["valid_trades"]), ([(2, "INVALID_RECORD")], 0))

    def test_malformed_feature_rows_fail_their_trade(self):
        head, good = table(FEATURE, [{}])
        for row in (good[:3], good + ["extra"], ["a", "", *good[2:]]):
            with self.subTest(row=row):
                r = audit_provenance(self.trades({}), self.write([head, row], "features.csv"))
                self.assertEqual(r["finding_counts"]["INVALID_RECORD"], 1)
                self.assertEqual((r["trades_failed"], r["trades_passed"], r["trades_unchecked"]), (["a"], [], []))

    # ---- Repeated and missing IDs ----

    def test_every_copy_of_a_repeated_id_is_left_out(self):
        r = audit(self.trades({}, {}, {"trade_id": "b"}, {}))
        self.assertLessEqual({(3, "DUPLICATE_ID"), (5, "DUPLICATE_ID")}, set(self.found(r)))
        self.assertEqual({f["trade_id"] for f in r["findings"]}, {"a"})
        self.assertEqual((r["valid_trades"], r["net_pnl"]), (1, 8))

    def test_a_broken_copy_of_a_repeated_id_leaves_out_the_good_one(self):
        head, good, other = table(TRADE, [{}, {"trade_id": "b"}])
        no_symbol = table(TRADE, [{"symbol": ""}])[1]
        for name, broken in (("no symbol", no_symbol), ("too few fields", good[:5]), ("too many", good + ["extra"])):
            for order in ([broken, good], [good, broken]):
                with self.subTest(broken=name, broken_first=order[0] is broken):
                    r = audit(self.write([head, *order, other]))
                    self.assertEqual(r["finding_counts"], {"DUPLICATE_ID": 1, "INVALID_RECORD": 1})
                    self.assertEqual((r["valid_trades"], r["net_pnl"]), (1, 8))

    def test_line_numbers_are_right_after_blank_lines(self):
        head, good, bad = table(TRADE, [{}, {"trade_id": "b", "side": "buy"}])
        self.assertEqual(self.found(audit(self.write([head, good, [], bad]))), [(4, "INVALID_RECORD")])

    def test_unclassified_trade_gives_exit_code_1_and_a_reason(self):
        ledger, features = self.trades({}), self.features({})
        nothing = {**audit_provenance(ledger, features), "trades_passed": []}
        out = io.StringIO()
        with (mock.patch("provenance.audit_provenance", return_value=nothing), contextlib.redirect_stdout(out),
              mock.patch.object(sys, "argv", ["audit.py", str(ledger), "--provenance", str(features)])):
            self.assertEqual(audit_main(), 1)
        self.assertEqual(json.loads(out.getvalue())["provenance"]["unverified"]["trade_reasons"], {"a": ["NOT_CLASSIFIED"]})

    def test_reconciliation_uses_the_printed_digits(self):
        price = {"entry_price": "0", "multiplier": "1", "fees": "0"}
        ledger = self.trades({**price, "exit_price": "1000000000000000.125"},
                             {**price, "trade_id": "late", "side": "short", "exit_price": "1000000000000000"},
                             {**price, "trade_id": "none", "side": "short", "exit_price": "0.125"})
        r = audit(ledger, provenance=self.features({}, {"trade_id": "late", **LATE}))["provenance"]
        self.assertFalse(r["reconciliation"]["reconciled"])

    def test_rows_without_an_id_are_not_repeats_of_each_other(self):
        r = audit(self.trades({"trade_id": ""}, {"trade_id": " "}, {}))
        self.assertEqual(r["finding_counts"], {"INVALID_RECORD": 2})
        self.assertEqual(r["valid_trades"], 1)

    def test_spaces_around_an_id_do_not_hide_a_repeat(self):
        r = audit(self.trades({}, {"trade_id": " a "}))
        self.assertEqual((set(r["finding_counts"]), r["valid_trades"]), ({"DUPLICATE_ID"}, 0))

    def test_a_broken_second_copy_still_makes_the_id_ambiguous(self):
        r = audit(self.trades({}, {"exit_price": "abc"}))
        self.assertEqual((set(r["finding_counts"]), r["valid_trades"]), ({"DUPLICATE_ID", "INVALID_RECORD"}, 0))

    def test_rows_without_an_id_are_missing_not_repeated(self):
        r = audit(self.trades({"trade_id": ""}, {"trade_id": "  "}, {}))
        self.assertEqual((r["finding_counts"], r["valid_trades"]), ({"INVALID_RECORD": 2}, 1))

    def test_features_cannot_pass_a_repeated_or_missing_id(self):
        r = audit_provenance(self.trades({}, {}, {"trade_id": ""}, {"trade_id": "b"}), self.features({}, {"trade_id": "b"}))
        self.assertEqual(self.found(r), [(2, "UNUSABLE_LEDGER_ROW"), (3, "UNUSABLE_LEDGER_ROW"), (4, "UNUSABLE_LEDGER_ROW")])
        self.assertEqual((r["trades_passed"], r["trades_unchecked"]), (["b"], []))
        self.assertIn("a", r["trades_failed"])

    # ---- Failed and unverified trades, up to the page's report ----

    def test_page_and_command_line_agree_on_every_status(self):
        trades = self.trades({"trade_id": "passed"}, {"trade_id": "late"}, {"trade_id": "no-inputs"},
                             {"trade_id": "twice"}, {"trade_id": "twice"}, {"trade_id": ""}, {"trade_id": "bad", "fees": "-1"})
        features = self.features({"trade_id": "passed"}, {"trade_id": "late", **LATE}, {"trade_id": "twice"},
                                 {"trade_id": "bad"}, {"trade_id": "nobody"})
        ledger, checked = (json.loads(self.program(*command).stdout) for command in
                           (("audit.py", trades), ("provenance.py", trades, features)))
        self.assertEqual((ledger["valid_trades"], ledger["net_pnl"]), (3, 24))
        self.assertEqual((checked["trades_passed"], checked["trades_unchecked"]), (["bad", "passed"], ["no-inputs"]))
        self.assertEqual(checked["trades_failed"], ["", "late", "twice"])

        view = adapter.run(trades, features, "findings", bootstrap=1000)
        self.assertEqual({t["id"]: t["status"] for t in view["trades"]}, {
            "late": "failed", "no-inputs": "unverified", "twice": "excluded", "": "excluded", "bad": "excluded",
            "nobody": "unmatched"})  # "passed" has nothing to show. "bad" passed one check but not the other.
        self.assertEqual(view["rows_excluded"], 4)
        text = adapter.report(view, {"trades.csv": "t.csv", "features.csv": "f.csv"}, "v", "now")
        for line in ("Original, recalculated: +24.00 (3 trades; 4 rows left out by the trade-file checks)",
                     "Failed trades: 1. Unverified trades: 1.", "[FAILED] late", "[UNVERIFIED] no-inputs (row 4)",
                     "[LEFT OUT] twice (row 5, 6)", "[LEFT OUT] (no trade ID) (row 7)", "[LEFT OUT] bad (row 8)",
                     "[NOT IN TRADE FILE] nobody"):
            self.assertIn(line, text)

    def test_exit_codes(self):
        good, late = self.features({}), self.write(table(FEATURE, [LATE]), "late.csv")
        none, missing = self.write(table(FEATURE, []), "none.csv"), self.folder/"missing.csv"
        trades = self.trades({})
        for name, paths, code in (("audit.py", [trades], 0), ("audit.py", [missing], 2), ("audit.py", [good], 2),
                                  ("provenance.py", [trades, good], 0), ("provenance.py", [trades, late], 1),
                                  ("provenance.py", [trades, none], 1), ("provenance.py", [trades, missing], 2)):
            with self.subTest(name=name, files=[p.name for p in paths]):
                done = self.program(name, *paths)
                self.assertEqual(done.returncode, code)
                if code == 2:
                    self.assertEqual(done.stdout, "")
                    self.assertIn("Audit failed", done.stderr)
        self.assertEqual(self.program("audit.py", self.trades({"side": "buy"})).returncode, 1)


class ReleaseTests(unittest.TestCase):
    def test_every_sample_file_uses_the_made_up_symbol(self):
        files = [p for folder in ("examples", "web/cases") for p in (ROOT/folder).glob("*.csv")]
        self.assertGreaterEqual(len(files), 14)
        for path in files:
            with self.subTest(path=path.name), path.open(newline="", encoding="utf-8-sig") as f:
                self.assertLessEqual({row.get("symbol") or "SYNTH" for row in csv.DictReader(f)}, {"SYNTH"})

    def test_only_the_workflow_started_by_hand_can_publish(self):
        for path in (ROOT/".github/workflows").iterdir():
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                self.assertNotIn("pull_request_target", text)
                self.assertNotIn("secrets.", text)
                if path.name == "publish-try-page.yml":
                    self.assertIn("\non:\n  workflow_dispatch:\n\n", text)
                else:
                    self.assertNotIn("write", text)
                    self.assertNotIn("deploy-pages", text)


if __name__ == "__main__":
    unittest.main()
