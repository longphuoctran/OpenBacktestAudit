"""Rows that vanish, totals that do not add up, and hashes of other contents. All rows are made up."""
import contextlib
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from audit import audit
from provenance import audit_provenance

ROOT = Path(__file__).resolve().parents[1]
LEDGER_HEAD = ("trade_id,symbol,side,data_asof,signal_time,entry_time,exit_time,"
               "entry_price,exit_price,quantity,multiplier,fees,note")
FEATURE_HEAD = "trade_id,feature,available_at,bar_start,bar_end,note"


def trade(tid, exit_price=102, note="", entry_price=100, multiplier=10, fees=2):
    return (f"{tid},SYNTH,long,2026-01-05T14:35:00Z,2026-01-05T14:35:00Z,2026-01-05T14:36:00Z,"
            f"2026-01-05T15:00:00Z,{entry_price},{exit_price},1,{multiplier},{fees},{note}")


def amount(tid, net):
    """A trade that makes exactly this much."""
    return trade(tid, net, entry_price=0, multiplier=1, fees=0)


def feature(tid, note="", close="14:35"):
    return f"{tid},close,2026-01-05T{close}:00Z,2026-01-05T14:30:00Z,2026-01-05T{close}:00Z,{note}"


def late(tid, note=""):
    return feature(tid, note, close="15:00")


class FileIntegrityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, name, *lines):
        path = self.folder/name
        path.write_bytes(("\n".join(lines) + "\n").encode())
        return path

    def ledger(self, *rows):
        return self.write("ledger.csv", LEDGER_HEAD, *rows)

    def features(self, *rows):
        return self.write("features.csv", FEATURE_HEAD, *rows)

    def run_cli(self, program, *args):
        return subprocess.run([sys.executable, str(ROOT/program), *map(str, args)],
                              capture_output=True, text=True)

    def assert_refused(self, reason, program, *args):
        done = self.run_cli(program, *args)
        self.assertEqual((done.returncode, done.stdout), (2, ""))
        self.assertRegex(done.stderr, "^Audit failed: .*" + reason)

    # ---- 1. Malformed CSV must not hide trades or lookahead ----

    def test_stray_quote_cannot_hide_losing_trades(self):
        hidden = trade("B", 50), trade("C", 40)
        features = self.features(feature("A"), feature("B"), feature("C"))
        for name, rows in (("never closed", [trade("A", note='"oops'), *hidden]),
                           ("closed later", [trade("A", note='"oops'), *hidden, trade("D", note='"')]),
                           ("text after quote", [trade("A", note='"oops'), *hidden, trade("D", note='"x"')])):
            with self.subTest(name):
                ledger = self.ledger(*rows)
                self.assert_refused("line", "audit.py", ledger)
                self.assert_refused("line", "audit.py", ledger, "--provenance", features)
                self.assert_refused("line", "provenance.py", ledger, features)

    def test_unbalanced_quote_on_a_single_line_is_refused(self):
        for note in ('"oops', '"closed"then text'):
            with self.subTest(note=note):
                path = self.folder/"last.csv"
                path.write_text(LEDGER_HEAD + "\n" + trade("A", note=note))  # No line break at the end.
                self.assert_refused("line 2", "audit.py", path)

    def test_stray_quote_cannot_hide_lookahead(self):
        ledger = self.ledger(trade("A"))
        for name, rows in (("never closed", [feature("A", '"oops'), late("A")]),
                           ("closed later", [feature("A", '"oops'), late("A", '"')])):
            with self.subTest(name):
                features = self.features(*rows)
                self.assert_refused("line", "audit.py", ledger, "--provenance", features)
                self.assert_refused("line", "provenance.py", ledger, features)

    def test_row_with_a_missing_optional_field_is_an_error(self):
        short = trade("A").rsplit(",", 1)[0]
        r = audit(self.ledger(short, trade("B")))
        self.assertEqual((r["finding_counts"], r["valid_trades"]), ({"INVALID_RECORD": 1}, 1))
        r = audit_provenance(self.ledger(trade("A")), self.features(feature("A").rsplit(",", 1)[0]))
        self.assertEqual((r["finding_counts"]["INVALID_RECORD"], r["trades_failed"]), (1, ["A"]))

    def test_correct_quotes_and_line_endings_still_work(self):
        rows = [LEDGER_HEAD, trade("A", note='"said ""hi"", then left"'), "", trade("B", note='5" pipe')]
        for end in ("\n", "\r\n"):
            with self.subTest(end=end):
                path = self.folder/"quoted.csv"
                path.write_bytes(b"\xef\xbb\xbf" + end.join(rows).encode())
                r = audit(path)
                self.assertEqual((r["valid_trades"], r["net_pnl"], r["findings"]), (2, 36, []))

    # ---- 2. Reported totals must match the baseline ----

    def test_large_amounts_still_add_up(self):
        ledger = self.ledger(amount("A", "1e16"), amount("B", 1), amount("C", "-1e16"))
        r = audit(ledger, provenance=self.features(feature("A"), late("B")))
        p = r["provenance"]
        parts = [p[k]["net_pnl"] for k in ("validated", "failed", "unverified")]
        self.assertEqual((parts, r["net_pnl"]), ([1e16, 1, -1e16], 1))
        self.assertTrue(p["reconciliation"]["reconciled"])

    def test_totals_that_do_not_match_are_never_reconciled(self):
        # 1e16 + 1 cannot be stored as a decimal number, so the validated total loses 1.
        ledger = self.ledger(amount("A", "1e16"), amount("D", 1), amount("C", "-1e16"))
        features = self.features(feature("A"), feature("D"), feature("C"))
        p = audit(ledger, provenance=features)["provenance"]
        self.assertTrue(p["reconciliation"]["reconciled"])
        features = self.features(feature("A"), feature("D"), late("C"))
        p = audit(ledger, provenance=features)["provenance"]
        printed = p["baseline"]["net_pnl"] - sum(p[k]["net_pnl"] for k in ("validated", "failed", "unverified"))
        self.assertEqual((printed, p["reconciliation"]["net_pnl_difference"]), (1, 1))
        self.assertFalse(p["reconciliation"]["reconciled"])

    def unreconciled(self):
        """Real files whose validated total loses 1, as in the test above."""
        return (self.ledger(amount("A", "1e16"), amount("D", 1), amount("C", "-1e16")),
                self.features(feature("A"), feature("D"), late("C")))

    def test_failed_reconciliation_gives_exit_code_2_without_totals(self):
        ledger, features = self.unreconciled()
        for extra in ((), ("--bootstrap", 1000)):
            with self.subTest(extra):
                self.assert_refused("do not add up .*difference 1\\)", "audit.py", ledger, "--provenance", features, *extra)

    def test_difference_beyond_28_digits_is_not_rounded_away(self):
        # The baseline prints as 1e28, and so does the validated total: the failed 0.5 is missing.
        ledger = self.ledger(amount("A", "1e28"), amount("B", 0.5))
        features = self.features(feature("A"), late("B"))
        r = audit(ledger, provenance=features)["provenance"]["reconciliation"]
        self.assertEqual((r["net_pnl_difference"], r["reconciled"]), (-0.5, False))
        self.assert_refused("difference -0.5", "audit.py", ledger, "--provenance", features)

    def test_same_files_without_provenance_still_give_totals(self):
        done = self.run_cli("audit.py", self.unreconciled()[0])
        r = json.loads(done.stdout)
        self.assertEqual((done.returncode, done.stderr, r["net_pnl"], r["valid_trades"]), (0, "", 1, 3))
        self.assertNotIn("provenance", r)

    def run_main(self, *args):
        import audit as program
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["audit.py", *map(str, args)]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = program.main()
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def test_lost_or_extra_row_gives_exit_code_2_without_totals(self):
        # No file is known to cause this, so the list of rows is changed on its way to the split.
        import audit as program
        files = self.ledger(trade("A"), trade("B")), "--provenance", self.features(feature("A"), feature("B"))
        self.assertEqual(self.run_main(*files)[0], 0)
        split = program.screen
        for name, change in (("lost", lambda rows: rows[:-1]), ("listed twice", lambda rows: rows + rows[-1:])):
            def changed(path, features, sha256, rows, *rest):
                return split(path, features, sha256, change(rows), *rest)

            with self.subTest(name), mock.patch.object(program, "screen", changed):
                code, out, err = self.run_main(*files)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("do not add up", err)

    def test_one_failed_or_unverified_trade_alone_gives_exit_code_1(self):
        # Without any finding, so that only the category can cause the exit code.
        import audit as program
        for failed, unverified, code in ((0, 0, 0), (1, 0, 1), (0, 1, 1)):
            result = {"findings": [], "provenance": {
                "findings": [], "failed": {"trades": failed}, "unverified": {"trades": unverified},
                "reconciliation": {"reconciled": True}}}
            with self.subTest(failed=failed, unverified=unverified), \
                    mock.patch.object(program, "audit", return_value=result):
                self.assertEqual(self.run_main("x.csv")[0], code)

    def test_failed_trade_keeps_exit_code_1_and_totals(self):
        done = self.run_cli("audit.py", self.ledger(trade("A"), trade("B")), "--provenance",
                            self.features(feature("A"), late("B")))
        p = json.loads(done.stdout)["provenance"]
        self.assertEqual((done.returncode, p["failed"]["trades"], p["reconciliation"]["reconciled"]), (1, 1, True))

    def test_total_too_large_to_print_is_refused(self):
        ledger = self.ledger(amount("A", "1e308"), amount("B", "1e308"))
        self.assert_refused("", "audit.py", ledger)

    # ---- 3. The hash must belong to the contents that were used ----

    def test_hash_and_totals_come_from_the_same_contents(self):
        ledger = self.ledger(trade("A"))
        first, second = ledger.read_bytes(), ledger.read_bytes().replace(b",102,", b",999,")
        net = {hashlib.sha256(first).hexdigest(): 18, hashlib.sha256(second).hexdigest(): 8988}
        read = Path.read_bytes

        def read_then_change(path):
            data = read(path)
            path.write_bytes(second)  # Another program saves the file just after it was read.
            return data

        with mock.patch.object(Path, "read_bytes", read_then_change):
            r = audit(ledger)
        self.assertEqual(r["net_pnl"], net[r["sha256"]])

    # ---- 4. An empty ledger is not a clean one ----

    def test_empty_ledger_fails(self):
        features = self.features(feature("A"))
        for name, lines in (("headers only", [LEDGER_HEAD]), ("blank lines", [LEDGER_HEAD, "", ""]), ("nothing", [""])):
            with self.subTest(name):
                ledger = self.write("empty.csv", *lines)
                self.assert_refused("", "audit.py", ledger)
                self.assert_refused("", "audit.py", ledger, "--provenance", features)
                self.assert_refused("", "provenance.py", ledger, features)


if __name__ == "__main__":
    unittest.main()
