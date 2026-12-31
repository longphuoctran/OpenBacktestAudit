"""Audit transparent, closed-trade research ledgers. Python 3.10+, stdlib only."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from bootstrap import day_bootstrap

REQUIRED = {
    "trade_id", "symbol", "side", "data_asof", "signal_time", "entry_time",
    "exit_time", "entry_price", "exit_price", "quantity", "multiplier", "fees",
}
OPTIONAL = {"reported_net", "initial_risk", "entry_bid", "entry_ask", "exit_bid", "exit_ask"}

def timestamp(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.utcoffset() is None:
        raise ValueError("timestamp must have an explicit UTC offset")
    return t.astimezone(timezone.utc)

def number(value, minimum=None):
    x = float(value)
    if not math.isfinite(x) or (minimum is not None and x < minimum):
        raise ValueError("invalid finite numeric value")
    return x

def audit(path, drop_best=5, bootstrap=0, confidence=0.95, seed=0, day_timezone="UTC"):
    path = Path(path)
    raw = path.read_bytes()
    findings, trades, seen = [], [], set()
    def issue(row, trade_id, code, message, severity="error"):
        findings.append(dict(row=row, trade_id=trade_id, code=code,
                             severity=severity, message=message))
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []
        missing = REQUIRED - set(headers)
        if missing or len(headers) != len(set(headers)):
            repeated = [f"{name!r} (repeated)" for name, count in Counter(headers).items() if count > 1]
            raise ValueError("missing required columns or repeated headers: "
                             + ", ".join(sorted(missing) + repeated))
        for i, row in enumerate(reader, 2):
            tid = (row.get("trade_id") or "").strip()
            before = len(findings)
            try:
                if None in row or any(row.get(k) is None for k in REQUIRED):
                    raise ValueError("malformed CSV record")
                if not tid or not (row["symbol"] or "").strip():
                    raise ValueError("trade_id and symbol are required")
                if tid in seen:
                    issue(i, tid, "DUPLICATE_ID", "trade ID has already appeared")
                seen.add(tid)
                side = row["side"].strip().lower()
                if side not in ("long", "short"):
                    raise ValueError("side must be long or short")
                sign = 1 if side == "long" else -1
                data, signal, entry, exit = [timestamp(row[k]) for k in
                    ("data_asof", "signal_time", "entry_time", "exit_time")]
                if data > signal:
                    issue(i, tid, "FUTURE_DATA", "latest declared input occurs after decision")
                if signal > entry:
                    issue(i, tid, "EARLY_ENTRY", "entry predates signal")
                if exit < entry:
                    issue(i, tid, "EARLY_EXIT", "exit predates entry")
                if entry == exit:
                    issue(i, tid, "SAME_TIMESTAMP", "intrabar ordering cannot be established",
                          "warning")
                ep, xp = [number(row[k]) for k in ("entry_price", "exit_price")]
                qty, mult, fees = [number(row[k], 0) for k in ("quantity", "multiplier", "fees")]
                if qty <= 0 or mult <= 0:
                    raise ValueError("quantity and multiplier must be positive")
                gross = sign * (xp - ep) * qty * mult
                net = gross - fees
                if not math.isfinite(net):
                    raise ValueError("P&L overflow")
                if row.get("reported_net", "").strip():
                    reported = number(row["reported_net"])
                    if not math.isclose(net, reported, rel_tol=0, abs_tol=0.01):
                        issue(i, tid, "PNL_MISMATCH", "reported P&L differs from recalculated P&L")
                for leg, price, buy in (("entry", ep, side == "long"),
                                         ("exit", xp, side == "short")):
                    b, a = row.get(leg+"_bid", "").strip(), row.get(leg+"_ask", "").strip()
                    if not b and not a:
                        continue
                    if not b or not a:
                        issue(i, tid, "INCOMPLETE_QUOTE", leg+" quote missing bid or ask", "warning")
                        continue
                    bid, ask = number(b), number(a)
                    if bid > ask:
                        issue(i, tid, "CROSSED_QUOTE", leg+" bid exceeds ask")
                    elif (buy and price < ask - 1e-8) or (not buy and price > bid + 1e-8):
                        issue(i, tid, "OPTIMISTIC_FILL", leg+" is better than the stated marketable quote; limit fills require evidence", "warning")
                risk = None
                if row.get("initial_risk", "").strip():
                    risk = number(row["initial_risk"], 0)
                    if risk <= 0:
                        raise ValueError("initial_risk must be positive")
                if any(x["severity"] == "error" for x in findings[before:]):
                    continue
                trades.append(dict(id=tid, entry=entry, exit=exit, net=net, fees=fees, risk=risk))
            except (ValueError, TypeError, AttributeError, OverflowError) as exc:
                issue(i, tid, "INVALID_RECORD", str(exc))
    # Do not count identified duplicate IDs at all, even if the first row appeared valid.
    duplicate_ids = {f["trade_id"] for f in findings if f["code"] == "DUPLICATE_ID"}
    trades = [t for t in trades if t["id"] not in duplicate_ids]
    pnl = [t["net"] for t in trades]
    realized = defaultdict(float)
    for t in trades:
        realized[t["exit"]] += t["net"]
    equity = peak = drawdown = 0.0
    for now in sorted(realized):
        equity += realized[now]
        peak = max(peak, equity)
        drawdown = max(drawdown, peak-equity)
    wins, losses = sum(v > 0 for v in pnl), sum(v < 0 for v in pnl)
    r_values = [t["net"]/t["risk"] for t in trades if t["risk"] is not None]
    result = {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "valid_trades": len(trades), "wins": wins, "losses": losses,
        "flat": len(pnl)-wins-losses, "win_rate": wins/len(pnl) if pnl else None,
        "net_pnl": sum(pnl), "double_fee_net": sum(t["net"]-t["fees"] for t in trades),
        "without_best_n": drop_best,
        "without_best_net": sum(sorted(pnl)[:max(0,len(pnl)-drop_best)]),
        "worst_trade": min(pnl) if pnl else None,
        "closed_trade_drawdown": drawdown, "trades_with_risk": len(r_values),
        "net_r": sum(r_values) if r_values else None,
        "findings": findings,
        "finding_counts": dict(Counter(x["code"] for x in findings)),
        "limitations": [
            "Summaries exclude rows with errors and all duplicate IDs; inspect exclusions.",
            "Declared as-of timestamps cannot prove underlying features are causal.",
            "Quoted prices are not guaranteed fills; quote freshness is not validated.",
            "Closed-trade drawdown omits unrealized losses, margin and liquidation.",
            "No data completeness, strategy profitability, or statistical edge is certified.",
        ],
    }
    if bootstrap:
        result["day_bootstrap"] = day_bootstrap(trades, bootstrap, confidence, seed, day_timezone)
        result["limitations"].append(
            "Bootstrap intervals assume days are independent and alike; they do not correct "
            "for biased data, for trying many strategies, or for changing markets.")
    return result

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("csv", type=Path)
    p.add_argument("--drop-best", type=int, default=5)
    p.add_argument("--bootstrap", type=int, default=0, metavar="N",
                   help="add whole-day bootstrap intervals from N resamples (off by default)")
    p.add_argument("--confidence", type=float, default=0.95, help="interval level, default 0.95")
    p.add_argument("--seed", type=int, default=0, help="random seed, default 0")
    p.add_argument("--day-timezone", default="UTC", metavar="ZONE",
                   help="time zone that defines a day, such as America/New_York (default UTC)")
    args = p.parse_args()
    if args.drop_best < 0:
        p.error("--drop-best must be nonnegative")
    try:
        result = audit(args.csv, args.drop_best, args.bootstrap, args.confidence,
                       args.seed, args.day_timezone)
    except (OSError, ValueError) as exc:
        p.exit(2, f"Audit failed: {exc}\n")
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(any(f["severity"] == "error" for f in result["findings"]))

if __name__ == "__main__":
    raise SystemExit(main())
