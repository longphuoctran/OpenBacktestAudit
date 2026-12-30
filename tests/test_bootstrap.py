import csv
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from unittest import mock
from audit import audit
from bootstrap import day_bootstrap, quantile

ROOT = Path(__file__).resolve().parents[1]
CLEAN, SAME_DAY = ROOT/"examples/clean.csv", ROOT/"examples/same_day_trades.csv"
START = datetime(2026, 1, 5, 15, tzinfo=timezone.utc)

def trade(day, net, minutes=0):
    entry = START + timedelta(days=day, minutes=minutes)
    return dict(entry=entry, exit=entry + timedelta(minutes=10), net=net)

class NoOffset(tzinfo):
    """A tzinfo that gives no offset, which Python also treats as host time."""
    def utcoffset(self, when):
        return None

@contextmanager
def host_zone(name):
    """Run as if the computer were set to this time zone."""
    try:
        with mock.patch.dict(os.environ, TZ=name):
            time.tzset()
            yield
    finally:
        time.tzset()

def width(interval):
    return interval[1] - interval[0]

class BootstrapTests(unittest.TestCase):
    def test_off_by_default(self):
        r = audit(CLEAN, 1)
        self.assertNotIn("day_bootstrap", r)
        self.assertEqual(len(r["limitations"]), 5)
    def test_two_days_by_hand(self):
        # Days net +17 and -12. A resample is (-12,-12), mixed or (17,17) with chances
        # 1/4, 1/2 and 1/4, so the exact 95% percentile interval is [-12, 17].
        b = audit(CLEAN, 1, bootstrap=2000)["day_bootstrap"]
        self.assertEqual((b["days_with_trades"], b["trades"]), (2, 2))
        self.assertAlmostEqual(b["mean_net_per_day"], 2.5)
        for key in ("mean_net_per_day_interval", "mean_net_per_trade_interval"):
            self.assertAlmostEqual(b[key][0], -12)
            self.assertAlmostEqual(b[key][1], 17)
    def test_per_trade_and_per_day_differ(self):
        b = day_bootstrap([trade(0, 1), trade(0, 1, 30), trade(0, 1, 60), trade(1, 9)], 1000)
        self.assertAlmostEqual(b["mean_net_per_trade"], 3)
        self.assertAlmostEqual(b["mean_net_per_day"], 6)
        self.assertEqual(b["largest_day_trades"], 3)
    def test_repeatable(self):
        first = audit(SAME_DAY, bootstrap=1000, seed=4)["day_bootstrap"]
        self.assertEqual(first, audit(SAME_DAY, bootstrap=1000, seed=4)["day_bootstrap"])
        other = audit(SAME_DAY, bootstrap=1000, seed=5)["day_bootstrap"]
        self.assertNotEqual(first["mean_net_per_day_interval"], other["mean_net_per_day_interval"])
    def test_row_order_does_not_matter(self):
        rng = random.Random(1)
        trades = [trade(d, rng.gauss(0, 10), m) for d in range(35) for m in (0, 30, 60)]
        expected = day_bootstrap(trades, 1000)
        rng.shuffle(trades)
        self.assertEqual(day_bootstrap(trades, 1000), expected)
    def test_repeated_trades_add_no_evidence(self):
        # Five copies of each day's trade carry no more information than one copy.
        rng = random.Random(2)
        nets = [rng.gauss(0, 10) for _ in range(40)]
        once = day_bootstrap([trade(d, x) for d, x in enumerate(nets)], 2000)
        copied = day_bootstrap([trade(d, x, m) for d, x in enumerate(nets) for m in range(5)], 2000)
        spread = day_bootstrap([trade(5*d+m, x) for d, x in enumerate(nets) for m in range(5)], 2000)
        key = "mean_net_per_trade_interval"
        for a, b in zip(once[key], copied[key]):
            self.assertAlmostEqual(a, b)
        # Treating the copies as separate days would shrink the interval by about sqrt(5).
        self.assertAlmostEqual(width(copied[key]) / width(spread[key]), 5**.5, delta=.25)
    def test_matches_normal_theory_for_many_days(self):
        rng = random.Random(3)
        nets = [rng.gauss(1, 10) for _ in range(400)]
        mean = sum(nets) / 400
        error = (sum((x-mean)**2 for x in nets) / 400)**.5 / 20
        low, high = day_bootstrap([trade(d, x) for d, x in enumerate(nets)],
                                  4000)["mean_net_per_day_interval"]
        self.assertAlmostEqual(low, mean - 1.96*error, delta=.1)
        self.assertAlmostEqual(high, mean + 1.96*error, delta=.1)
    def test_higher_confidence_is_wider(self):
        key = "mean_net_per_day_interval"
        wide, narrow = [audit(SAME_DAY, bootstrap=2000, confidence=c)["day_bootstrap"][key]
                        for c in (.99, .8)]
        self.assertGreater(width(wide), width(narrow))
    def test_same_day_example(self):
        # The README example: a positive total whose whole-day interval still includes zero.
        r = audit(SAME_DAY, bootstrap=10000)
        self.assertEqual(r["findings"], [])
        self.assertGreater(r["net_pnl"], 0)
        low, high = r["day_bootstrap"]["mean_net_per_trade_interval"]
        self.assertLess(low, 0)
        self.assertGreater(high, 0)
        with SAME_DAY.open() as f:
            nets = [float(row["reported_net"]) for row in csv.DictReader(f)]
        by_trade = day_bootstrap([trade(d, x) for d, x in enumerate(nets)], 10000)
        self.assertGreater(by_trade["mean_net_per_trade_interval"][0], 0)
    def test_time_zone_moves_the_day(self):
        # 01:00 UTC on Jan 7 is still the evening of Jan 6 in New York.
        trades = [trade(0, 5), trade(1, 5), trade(1, -5, 600)]
        self.assertEqual(day_bootstrap(trades, 1000)["days_with_trades"], 3)
        self.assertEqual(day_bootstrap(trades, 1000, day_timezone="America/New_York")
                         ["days_with_trades"], 2)
    def test_missing_offset_is_rejected(self):
        for key in ("entry", "exit"):
            for zone in (None, NoOffset()):
                bad = trade(1, 3)
                bad[key] = bad[key].replace(tzinfo=zone)
                for trades in ([bad], [trade(0, 5), bad]):
                    with self.subTest(key=key, zone=zone, trades=len(trades)):
                        with self.assertRaisesRegex(ValueError, f"trade {key} must have"):
                            day_bootstrap(trades, 1000)
    @unittest.skipUnless(hasattr(time, "tzset"), "needs time.tzset")
    def test_host_time_zone_does_not_matter(self):
        # 01:00 and 18:00 UTC share a UTC day but fall on two days in Denver.
        aware = [trade(0, 5, -14*60), trade(0, 3, 3*60)]
        naive = [dict(t, entry=t["entry"].replace(tzinfo=None),
                      exit=t["exit"].replace(tzinfo=None)) for t in aware]
        results = []
        for host in ("UTC", "America/Denver"):
            with self.subTest(host), host_zone(host):
                results.append([day_bootstrap(aware, 1000, day_timezone=z)
                                for z in ("UTC", "America/Denver")])
                with self.assertRaises(ValueError):
                    day_bootstrap(naive, 1000)
        self.assertEqual(results[0], results[1])
        self.assertEqual([b["days_with_trades"] for b in results[0]], [1, 2])
    def test_overnight_trade_counts_on_exit_day(self):
        held = dict(entry=START, exit=START + timedelta(days=1), net=7)
        b = day_bootstrap([held, trade(1, 3)], 1000)
        self.assertEqual((b["days_with_trades"], b["multi_day_trades"]), (1, 1))
        b = day_bootstrap([held, trade(1, 3), trade(2, 1)], 1000)
        self.assertTrue(any("held past" in w for w in b["warnings"]))
    def test_too_few_days(self):
        self.assertIsNone(day_bootstrap([], 1000)["mean_net_per_trade"])
        one = day_bootstrap([trade(0, 5), trade(0, 7, 30)], 1000)
        self.assertEqual(one["mean_net_per_trade"], 6)
        self.assertIsNone(one["mean_net_per_trade_interval"])
        self.assertTrue(one["warnings"])
        for days, warned in ((29, True), (30, False)):
            b = day_bootstrap([trade(d, d % 3) for d in range(days)], 1000)
            self.assertEqual(bool(b["warnings"]), warned)
    def test_rows_with_errors_are_left_out(self):
        with SAME_DAY.open() as f:
            r = csv.DictReader(f)
            rows, fields = list(r), r.fieldnames
        rows[0]["reported_net"] = "999"
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"synthetic.csv"
            with p.open("w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader(); w.writerows(rows)
            b = audit(p, bootstrap=1000)["day_bootstrap"]
        self.assertEqual(b["trades"], len(rows)-1)
    def test_invalid_settings(self):
        for bad in ({"bootstrap":999}, {"bootstrap":-1}, {"confidence":0}, {"confidence":1},
                    {"confidence":float("nan")}, {"day_timezone":"Mars/Olympus"},
                    {"day_timezone":""}, {"day_timezone":"../UTC"}):
            with self.subTest(bad), self.assertRaises(ValueError):
                audit(CLEAN, **{"bootstrap":1000, **bad})
    def test_quantile(self):
        self.assertEqual([quantile([1, 2, 4], q) for q in (0, .25, .5, 1)], [1, 1.5, 2, 4])
    def test_command_line(self):
        def run(*args):
            return subprocess.run([sys.executable, str(ROOT/"audit.py"), str(CLEAN), *args],
                                  capture_output=True, text=True)
        good = run("--bootstrap", "1000", "--seed", "1", "--confidence", ".9")
        self.assertEqual(good.returncode, 0)
        b = json.loads(good.stdout)["day_bootstrap"]
        self.assertEqual((b["resamples"], b["seed"], b["confidence"]), (1000, 1, .9))
        self.assertEqual(run("--bootstrap", "5").returncode, 2)

if __name__ == "__main__":
    unittest.main()
