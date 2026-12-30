"""Write the page's synthetic example. Every number comes from a seeded random generator.

    python3 web/make_example.py

The story is made up too: a rule without an edge looks profitable because some of its
signals used candles that had not closed. The faults are planted, one of each kind.
"""
import csv
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[1]/"examples"
TRADES, FEATURES = EXAMPLES/"try_page_trades.csv", EXAMPLES/"try_page_features.csv"
TRADE_COLUMNS = ("trade_id symbol side data_asof signal_time entry_time exit_time entry_price exit_price "
                 "quantity multiplier fees reported_net entry_bid entry_ask exit_bid exit_ask").split()
FEATURE_COLUMNS = "trade_id feature bar_start bar_end available_at bar_seconds".split()
PEEKED = {6, 13, 21, 28, 37, 44, 52}  # Signals that used an unfinished candle.


def z(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def rows():
    rng = random.Random(20260105)
    minute = timedelta(minutes=1)
    trades, features = [], []
    day = datetime(2026, 1, 5, tzinfo=timezone.utc)
    number = 0
    while number < 60:
        if day.weekday() < 5:
            for hour in (15, 18)[:1 + (rng.random() < 0.45)]:
                number += 1
                if number > 60:
                    break
                tid = f"demo-{number:02}"
                signal = day + timedelta(hours=hour, minutes=5 * rng.randrange(6))
                entry, exit = signal + minute, signal + minute * rng.randrange(20, 90)
                side = rng.choice(("long", "short"))
                sign = 1 if side == "long" else -1
                move = rng.uniform(2.5, 6.0) if number in PEEKED else rng.gauss(0.1, 2.0)
                bid = round(rng.uniform(95, 105), 2)
                ask = round(bid + 0.05, 2)
                enter = ask if sign > 0 else bid
                leave = round(enter + sign * move, 2)
                xbid, xask = (leave, round(leave + 0.05, 2)) if sign > 0 else (round(leave - 0.05, 2), leave)
                net = round(sign * (leave - enter) * 10 - 2, 2)
                trades.append(dict(zip(TRADE_COLUMNS, (
                    tid, "SYNTH", side, z(signal), z(signal), z(entry), z(exit), enter, leave,
                    1, 10, 2, net, bid, ask, xbid, xask))))
                late = 5 * minute if number in PEEKED else 0 * minute
                features.append(dict(zip(FEATURE_COLUMNS, (
                    tid, "close_5m", z(signal - 5 * minute + late), z(signal + late), z(signal), 300))))
                features.append(dict(zip(FEATURE_COLUMNS, (
                    tid, "prior_day_high", "", "", z(day - timedelta(hours=3)), ""))))
        day += timedelta(days=1)

    def trade(n, **changes):
        trades[n - 1].update(changes)

    def moved(value, minutes):
        return z(datetime.fromisoformat(value.replace("Z", "+00:00")) + minutes * minute)

    # Trade file: one row per fault that the ledger checks look for.
    trade(9, data_asof=moved(trades[8]["signal_time"], 10))                 # FUTURE_DATA
    trade(17, entry_time=moved(trades[16]["signal_time"], -2))              # EARLY_ENTRY
    trade(24, reported_net=round(trades[23]["reported_net"] + 25, 2))       # PNL_MISMATCH
    trade(33, entry_bid=trades[32]["entry_ask"], entry_ask=trades[32]["entry_bid"])  # CROSSED_QUOTE
    trade(40, exit_ask="")                                                 # INCOMPLETE_QUOTE
    for n in (4, 19, 47):                                                   # OPTIMISTIC_FILL
        better = -0.03 if trades[n - 1]["side"] == "long" else 0.03
        price = round(trades[n - 1]["entry_price"] + better, 2)
        trade(n, entry_price=price, reported_net=round(trades[n - 1]["reported_net"] + 0.3, 2))
    for n in (55, 56, 57):                                                  # No quotes at all.
        trade(n, entry_bid="", entry_ask="", exit_bid="", exit_ask="")
    trades.append(dict(trades[29]))                                         # DUPLICATE_ID

    # Feature file: faults that only the feature check can see.
    def feature(n, name, **changes):
        next(f for f in features if f["trade_id"] == f"demo-{n:02}" and f["feature"] == name).update(changes)

    feature(35, "prior_day_high", available_at=moved(trades[34]["signal_time"], 30))  # FUTURE_FEATURE
    feature(42, "close_5m", bar_seconds=60)                                 # BAR_LENGTH_MISMATCH
    features = [f for f in features if f["trade_id"] not in ("demo-11", "demo-50")]  # MISSING_PROVENANCE
    return trades, features


def write(path, columns, records):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


if __name__ == "__main__":
    trades, features = rows()
    write(TRADES, TRADE_COLUMNS, trades)
    write(FEATURES, FEATURE_COLUMNS, features)
