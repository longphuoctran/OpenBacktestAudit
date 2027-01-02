import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT/"web"
sys.path.insert(0, str(WEB))

import adapter
import build
import make_example

TRADES, FEATURES = make_example.TRADES, make_example.FEATURES
HAS_TOTALS = "--provenance" in (ROOT/"audit.py").read_text(encoding="utf-8")


def cli(*arguments):
    done = subprocess.run([sys.executable, *map(str, arguments)], cwd=ROOT, capture_output=True,
                          text=True, encoding="utf-8", check=False)
    return done.returncode, done.stdout


class AdapterTests(unittest.TestCase):
    def test_programs_give_the_command_line_output_unchanged(self):
        view = adapter.run(TRADES, FEATURES, bootstrap=1000)
        for run in view["runs"]:
            self.assertEqual((run["code"], run["out"]), cli(ROOT/run["command"][0], *run["command"][1:]))
        self.assertEqual([r["command"][0] for r in view["runs"]], ["audit.py", "provenance.py"])
        self.assertEqual(view["original"], json.loads(view["runs"][0]["out"]))

    def assert_nothing_hidden(self, view, minimum=1):
        """Every finding of both programs appears on its own trade, with its row and message."""
        found = Counter()
        for run in view["runs"]:
            findings = run["result"]["findings"] + run["result"].get("provenance", {}).get("findings", [])
            found.update((f["trade_id"], f["code"], f.get("feature"), f.get("file", "ledger"), f["row"])
                         for f in findings if f["code"] != "FUTURE_DATA")
        later = {(f["trade_id"], f["row"]) for r in view["runs"] for f in
                 r["result"]["findings"] + r["result"].get("provenance", {}).get("findings", []) if f["code"] == "FUTURE_DATA"}
        found.update((tid, "FUTURE_DATA", None, "ledger", row) for tid, row in later)  # Both programs report it.
        shown = Counter((t["id"], r["code"], r["feature"], r["file"], row)
                        for t in view["trades"] for r in t["reasons"] for row in r["rows"])
        self.assertEqual(found, shown)
        self.assertGreaterEqual(sum(shown.values()), minimum)

    def test_every_finding_is_shown(self):
        for ledger, features in ((TRADES, FEATURES), (WEB/"cases/broken_rows.csv", WEB/"cases/broken_features.csv"),
                                 (WEB/"cases/odd_text.csv", WEB/"cases/odd_features.csv")):
            for mode in ("findings", "totals") if HAS_TOTALS else ("findings",):
                view = adapter.run(ledger, features, mode, bootstrap=1000)
                self.assert_nothing_hidden(view, 10)
                text = adapter.report(view, {"trades.csv": "t.csv", "features.csv": "f.csv"}, "v", "now")
                for t in view["trades"]:
                    for r in t["reasons"]:
                        self.assertIn(r["code"], text)

    def run_rows(self, ledger, features, mode="findings"):
        """Audit changed copies of one good trade and one good feature row."""
        trade = {"trade_id": "a", "symbol": "SYNTH", "side": "long", "data_asof": "2026-01-05T14:35:00Z",
                 "signal_time": "2026-01-05T14:35:00Z", "entry_time": "2026-01-05T14:36:00Z",
                 "exit_time": "2026-01-05T15:00:00Z", "entry_price": 100, "exit_price": 101, "quantity": 1,
                 "multiplier": 10, "fees": 2, "entry_bid": "", "entry_ask": "", "exit_bid": "", "exit_ask": ""}
        feature = {"trade_id": "a", "feature": "close_5m", "bar_start": "2026-01-05T14:30:00Z",
                   "bar_end": "2026-01-05T14:35:00Z", "available_at": "2026-01-05T14:35:00Z"}
        with tempfile.TemporaryDirectory() as folder:
            paths = Path(folder)/"t.csv", Path(folder)/"f.csv"
            for path, base, changes in ((paths[0], trade, ledger), (paths[1], feature, features)):
                make_example.write(path, list(base), [{**base, **change} for change in changes])
            return adapter.run(*paths, mode, bootstrap=1000)

    def test_a_row_without_an_id_is_not_mixed_up_with_a_trade_of_that_name(self):
        for mode in ("findings", "totals") if HAS_TOTALS else ("findings",):
            view = self.run_rows([{"trade_id": ""}, {"trade_id": "ledger row 2"}], [], mode)
            self.assertEqual((view["counts"]["excluded"], view["counts"]["unverified"]), (1, 1))
            self.assertEqual([(t["id"], t["status"], t["rows"]) for t in view["trades"]],
                             [("", "excluded", [2]), ("ledger row 2", "unverified", [3])])
            self.assertEqual([r["code"] for r in view["trades"][1]["reasons"]], ["MISSING_PROVENANCE"])
            self.assert_nothing_hidden(view, 3)
            text = adapter.report(view, {"trades.csv": "t", "features.csv": "f"}, "v", "now")
            self.assertIn("[LEFT OUT] (no trade ID) (row 2)", text)
            self.assertIn("[UNVERIFIED] ledger row 2 (row 3)", text)

    def test_feature_rows_without_an_id_stay_apart_from_the_trade_file(self):
        view = self.run_rows([{"trade_id": ""}, {"trade_id": "features row 3"}],
                             [{"trade_id": ""}, {"trade_id": ""}, {"trade_id": "features row 3"}])
        self.assertEqual([(t["id"], t["status"], t["rows"]) for t in view["trades"]],
                         [("", "excluded", [2]), ("", "unmatched", []), ("", "unmatched", [])])
        self.assertEqual([t["reasons"][0]["rows"] for t in view["trades"][1:]], [[2], [3]])
        self.assertEqual(view["checked"]["trades_passed"], ["features row 3"])

    def test_different_findings_with_one_code_are_all_shown(self):
        quote = {"entry_bid": 101, "entry_ask": 102, "exit_bid": 99, "exit_ask": 100}
        late = "2026-01-05T14:40:00Z"
        view = self.run_rows([quote], [
            {"bar_end": late, "available_at": late},
            {"bar_start": "2026-01-05T14:25:00Z", "bar_end": late, "available_at": late},
            {"available_at": "yesterday"}, {"bar_start": ""}])
        lines = [(r["code"], r["detail"], r["rows"]) for r in view["trades"][0]["reasons"]]
        fills = [detail.split()[0] for code, detail, _ in lines if code == "OPTIMISTIC_FILL"]
        self.assertEqual(fills, ["entry", "exit"])
        self.assertIn(("INCOMPLETE_CANDLE", None, [2, 3]), lines)
        self.assertEqual([rows for code, _, rows in lines if code == "INVALID_RECORD"], [[4], [5]])
        self.assert_nothing_hidden(view, 10)

    def test_every_known_code_has_an_explanation(self):
        source = "".join((ROOT/name).read_text(encoding="utf-8") for name in ("audit.py", "provenance.py"))
        codes = set(re.findall(r'(?:issue|flag)\([^()]*?"([A-Z]+(?:_[A-Z]+)+)"', source))
        self.assertGreaterEqual(len(codes), 19)
        self.assertEqual(codes - set(adapter.CODES), set())

    def test_an_unknown_code_is_still_shown(self):
        kept = adapter.reasons([{"code": "NEW_CHECK", "severity": "error", "message": "something new", "row": 2}])
        self.assertEqual((kept[0]["section"], kept[0]["plain"]), ("records", "something new"))

    def test_example_categories(self):
        view = adapter.run(TRADES, FEATURES, bootstrap=1000)
        self.assertEqual(view["counts"], {"excluded": 5, "failed": 8, "unverified": 2, "unmatched": 0, "warning": 5})
        self.assertEqual((view["original"]["valid_trades"], view["rows_excluded"], view["input"]["rows"]), (55, 6, 61))
        planted = {f"demo-{n:02}" for n in make_example.PEEKED}
        self.assertEqual({t["id"] for t in view["trades"] if any(r["code"] == "INCOMPLETE_CANDLE" for r in t["reasons"])}, planted)

    def test_reported_total_counts_every_row_and_says_what_is_missing(self):
        facts = adapter.describe(TRADES)
        self.assertEqual((facts["reported_rows"], facts["reported_total"]), (61, 565.6))
        self.assertEqual((facts["prices"], facts["prices_with_quote"], facts["prices_without_quote"]), (122, 115, 6))
        self.assertIsNone(adapter.describe(WEB/"cases/overnight.csv")["reported_total"])
        broken = adapter.describe(WEB/"cases/broken_rows.csv")
        self.assertEqual((broken["rows"], broken["reported_rows"], broken["reported_unreadable"]), (17, 15, 1))

    def test_fee_levels_agree_with_the_audit(self):
        view = adapter.run(TRADES, None, bootstrap=1000)
        net = {x["times"]: x["net"] for x in view["fees"]["levels"]}
        self.assertEqual((net[1], net[2]), (view["original"]["net_pnl"], view["original"]["double_fee_net"]))
        self.assertAlmostEqual(net[3], net[1] - 2 * view["fees"]["fees"])
        self.assertAlmostEqual(net[1] - (view["fees"]["break_even"] - 1) * view["fees"]["fees"], 0)
        losing = {"valid_trades": 1, "net_pnl": -5, "double_fee_net": -7}
        self.assertIsNone(adapter.fee_test(losing)["break_even"])
        self.assertIsNone(adapter.fee_test({"valid_trades": 1, "net_pnl": 5, "double_fee_net": 5})["break_even"])

    def test_without_features_nothing_is_validated(self):
        for mode in ("findings", "off"):
            view = adapter.run(TRADES, FEATURES if mode == "off" else None, mode, bootstrap=1000)
            self.assertEqual((len(view["runs"]), view["split"], view["features_given"]), (1, None, False))
            text = adapter.report(view, {"trades.csv": "t.csv"}, "v", "now")
            self.assertIn("Validated: none.", text)
            self.assertIn(adapter.FILL_LIMIT, text)
            self.assertIn(adapter.FUTURE_LIMIT, text)

    def test_findings_mode_never_gives_a_validated_total(self):
        view = adapter.run(TRADES, FEATURES, "findings", bootstrap=1000)
        self.assertIsNone(view["split"])
        self.assertIsNone(view["validated_fees"])
        self.assertIn("waiting for review", adapter.report(view, {"trades.csv": "t", "features.csv": "f"}, "v", "now"))

    @unittest.skipUnless(HAS_TOTALS, "audit.py has no --provenance option yet")
    def test_totals_mode_uses_the_audit_split(self):
        view = adapter.run(TRADES, FEATURES, "totals", bootstrap=1000)
        code, out = cli(ROOT/"audit.py", *view["runs"][0]["command"][1:])
        self.assertEqual((view["runs"][0]["code"], view["runs"][0]["out"]), (code, out))
        split = json.loads(out)["provenance"]
        self.assertEqual(view["split"], split)
        self.assertEqual({t["id"] for t in view["trades"] if t["status"] == "failed"}, set(split["failed"]["trade_reasons"]))
        self.assertEqual({t["id"] for t in view["trades"] if t["status"] == "unverified"}, set(split["unverified"]["trade_reasons"]))

    @unittest.skipUnless(HAS_TOTALS, "audit.py has no --provenance option yet")
    def test_totals_that_do_not_add_up_are_never_shown(self):
        def amount(tid, net):
            return {"trade_id": tid, "entry_price": 0, "exit_price": net, "multiplier": 1, "fees": 0}

        late = {"bar_end": "2026-01-05T15:00:00Z", "available_at": "2026-01-05T15:00:00Z"}
        view = self.run_rows([amount("a", "1e16"), amount("b", 1), amount("c", "-1e16")],
                             [{"trade_id": "a"}, {"trade_id": "b"}, {"trade_id": "c", **late}], "totals")
        self.assertEqual((view["runs"][0]["code"], view["runs"][0]["out"]), (2, ""))
        self.assertIn("do not add up", view["error"])
        self.assertEqual(view.keys() & {"original", "split", "fees", "validated_fees"}, set())

    def test_unreadable_files_give_a_message(self):
        view = adapter.run(WEB/"cases/missing_column.csv", None, bootstrap=1000)
        self.assertEqual(view["runs"][0]["code"], 2)
        self.assertIn("missing required columns or repeated headers: fees", view["error"])
        with tempfile.TemporaryDirectory() as folder:
            for data in (b"", b"\xff\xfe\x00 not text", b"\x00" * 50):
                path = Path(folder)/"t.csv"
                path.write_bytes(data)
                self.assertTrue(adapter.run(path, None, bootstrap=1000)["error"])

    def test_names_from_a_file_cannot_add_report_lines(self):
        view = adapter.run(WEB/"cases/odd_text.csv", WEB/"cases/odd_features.csv", bootstrap=1000)
        text = adapter.report(view, {"trades.csv": "a\nVALIDATED.csv", "features.csv": "$(rm x).csv"}, "v", "now")
        self.assertIn("two?lines", text)
        self.assertNotIn("\nVALIDATED.csv", text)
        self.assertNotIn("\u202e", text)
        repeat = adapter.shown_command({"runs": [{"command": ["audit.py", "trades.csv"]}]}, {"trades.csv": "$(rm x).csv"})
        self.assertEqual(repeat, ["python3 audit.py '$(rm x).csv'"])


class SiteTests(unittest.TestCase):
    def read(self, name):
        return (WEB/name).read_text(encoding="utf-8")

    def test_pages_allow_connections_to_their_own_site_only(self):
        for name in ("index.html", "selfcheck.html"):
            policy = re.search(r'Content-Security-Policy" content="([^"]+)"', self.read(name))[1]
            rules = dict(rule.strip().split(" ", 1) for rule in policy.split(";"))
            self.assertEqual(rules["default-src"], "'none'")
            self.assertEqual(rules["connect-src"], "'self'")
            self.assertEqual(rules["form-action"], "'none'")
            self.assertNotIn("http", policy)
            self.assertNotIn("unsafe-inline", policy)
            self.assertNotIn("'unsafe-eval'", policy)

    def test_nothing_is_loaded_from_another_site(self):
        loaded = []

        class Loads(HTMLParser):
            def handle_starttag(self, tag, attributes):
                loaded.extend(v for k, v in attributes if k in ("src", "srcset", "data", "action") or (tag == "link" and k == "href"))

        for name in ("index.html", "selfcheck.html"):
            Loads().feed(self.read(name))
        self.assertIn("try.js", loaded)
        self.assertEqual([x for x in loaded if "//" in x], [])
        for name in build.PAGE:
            if name.endswith((".js", ".css")):
                self.assertNotRegex(re.sub(r"(?m)^\s*//.*$", "", self.read(name)), r"https?://", name)

    def test_file_text_is_never_used_as_markup(self):
        for name in ("try.js", "selfcheck.js"):
            self.assertNotRegex(self.read(name), r"innerHTML|outerHTML|insertAdjacentHTML|document\.write")

    def test_page_ids_match_the_script(self):
        ids = set(re.findall(r'\bid="([^"]+)"', self.read("index.html")))
        self.assertEqual(set(re.findall(r'\$\("([^"]+)"\)', self.read("try.js"))) - ids, set())

    def test_the_worker_gives_up_the_network_before_it_takes_a_file(self):
        code = self.read("worker.js")
        self.assertLess(code.index("goOffline();\n      postMessage"), code.index("data.job"))
        for name in ("fetch", "XMLHttpRequest", "WebSocket", "EventSource", "importScripts"):
            self.assertIn(f'"{name}"', code)

    def test_every_license_text_is_listed_and_every_listed_text_is_there(self):
        listed = set(re.findall(r"licenses/([\w.+-]+\.txt)", self.read("THIRD_PARTY.txt")))
        there = {p.name for p in (WEB/"licenses").iterdir()}
        self.assertEqual(listed, there)
        for name, words in (("pyodide-MPL-2.0.txt", "Mozilla Public License"), ("cpython-LICENSE.txt", "PYTHON SOFTWARE FOUNDATION LICENSE VERSION 2"),
                            ("cpython-incorporated-software.txt", "Mersenne Twister"), ("tzdata-APACHE-2.0.txt", "END OF TERMS AND CONDITIONS")):
            self.assertIn(words, self.read(f"licenses/{name}"))
        for version in re.findall(r"pyodide-([\d.]+)\.tgz|tzdata-([\d.]+)-py", " ".join((build.PYODIDE[0], build.TZDATA[0]))):
            self.assertRegex(self.read("THIRD_PARTY.txt"), rf"(Pyodide|tzdata) {re.escape(''.join(version))}:")

    def test_the_switch_is_valid(self):
        self.assertIn(build.provenance_mode(), ("off", "findings", "totals"))

    def test_a_changed_download_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"x.bin"
            path.write_bytes(b"changed")
            with self.assertRaises(SystemExit):
                build.WEB, kept = Path(folder), build.WEB
                try:
                    build.download((path.as_uri(), hashlib.sha256(b"original").hexdigest()))
                finally:
                    build.WEB = kept

    def test_the_example_is_what_its_script_makes(self):
        with tempfile.TemporaryDirectory() as folder:
            trades, features = make_example.rows()
            for path, columns, records in ((TRADES, make_example.TRADE_COLUMNS, trades),
                                           (FEATURES, make_example.FEATURE_COLUMNS, features)):
                made = Path(folder)/path.name
                make_example.write(made, columns, records)
                self.assertEqual(made.read_text(encoding="utf-8"), path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
