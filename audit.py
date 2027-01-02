"""Audit transparent, closed-trade research ledgers. Python 3.10+, stdlib only."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from fractions import Fraction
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

def read_csv(path, required):
    """Return (sha256, [(line number, record)]). Hash and records come from the same bytes.

    A stray quote can swallow the lines after it, so a file is refused when a quote is not
    closed properly or when a field contains a line break. Otherwise rows could vanish unseen.
    """
    raw = Path(path).read_bytes()
    # strict: a quote left open, or text after a closing quote, is an error.
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    headers, records = None, []
    try:
        for cells in reader:
            if any("\n" in cell or "\r" in cell for cell in cells):
                raise ValueError(f"a field ending on line {reader.line_num} contains a line break; "
                                 "check for a stray quote")
            if headers is None:
                headers = cells
                missing = required - set(headers)
                if missing or len(headers) != len(set(headers)):
                    repeated = [f"{name!r} (repeated)" for name, count in Counter(headers).items() if count > 1]
                    raise ValueError("missing required columns or repeated headers: "
                                     + ", ".join(sorted(missing) + repeated))
            elif cells:  # Blank lines are skipped.
                # None marks a record whose number of fields differs from the header.
                record = (dict(zip(headers, cells)) if len(cells) == len(headers) else
                          {**dict.fromkeys(headers), **dict(zip(headers, cells)), None: cells})
                records.append((reader.line_num, record))
    except csv.Error as exc:
        raise ValueError(f"malformed CSV near line {reader.line_num}: {exc}") from exc
    if headers is None:
        raise ValueError("missing required columns or repeated headers: " + ", ".join(sorted(required)))
    return hashlib.sha256(raw).hexdigest(), records

def number(value, minimum=None):
    x = float(value)
    if not math.isfinite(x) or (minimum is not None and x < minimum):
        raise ValueError("invalid finite numeric value")
    return x

def total(values):
    """Exactly rounded, so the order and grouping of trades cannot change a total."""
    values = list(values)
    return math.fsum(values) if values else 0

def summarize(trades, drop_best):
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
    return {
        "valid_trades": len(trades), "wins": wins, "losses": losses,
        "flat": len(pnl)-wins-losses, "win_rate": wins/len(pnl) if pnl else None,
        "net_pnl": total(pnl), "double_fee_net": total(t["net"]-t["fees"] for t in trades),
        "without_best_n": drop_best,
        "without_best_net": total(sorted(pnl)[:max(0,len(pnl)-drop_best)]),
        "worst_trade": min(pnl) if pnl else None,
        "closed_trade_drawdown": drawdown, "trades_with_risk": len(r_values),
        "net_r": total(r_values) if r_values else None,
    }

def screen(path, features, ledger_sha256, rows, trades, findings, drop_best):
    """Split ledger-valid trades by provenance. Returns (report, validated trades)."""
    from provenance import audit_provenance  # Imported here because it imports this module.
    checked = audit_provenance(path, features)
    if checked["ledger_sha256"] != ledger_sha256:
        raise ValueError("ledger changed while it was being audited")

    def index(found, key, severity):
        codes = defaultdict(set)
        for f in found:
            if f["severity"] == severity:
                codes[f[key]].add(f["code"])
        return codes

    row_errors = index(findings, "row", "error")
    errors = index(checked["findings"], "trade_id", "error")
    warnings = index(findings + checked["findings"], "trade_id", "warning")

    # Anything not explicitly passed or failed is unverified, never validated.
    passed, failed = set(checked["trades_passed"]), set(checked["trades_failed"])
    groups = {"validated": [], "failed": [], "unverified": []}
    category = {}
    for t in trades:
        category[t["id"]] = ("failed" if t["id"] in failed else
                             "validated" if t["id"] in passed else "unverified")
        groups[category[t["id"]]].append(t)

    def brief(group):
        full = summarize(group, 0)
        return {"trades": len(group), "wins": full["wins"], "losses": full["losses"],
                "flat": full["flat"], "net_pnl": full["net_pnl"]}

    def with_reasons(name):
        return {**brief(groups[name]), "trade_reasons": {
            t["id"]: sorted(errors[t["id"]]) or ["NOT_CLASSIFIED"] for t in groups[name]}}

    kept_rows = {t["row"] for t in trades}
    excluded = [{"row": row, "trade_id": tid,
                 # The first row of a repeated ID has no finding of its own.
                 "reasons": sorted(row_errors[row]) or ["DUPLICATE_ID"],
                 "provenance_reasons": sorted(errors[tid])}
                for row, tid in rows if row not in kept_rows]
    warned = {t["id"]: sorted(warnings[t["id"]]) for t in trades if warnings[t["id"]]}
    full = {"baseline": summarize(trades, drop_best),
            "validated": summarize(groups["validated"], drop_best)}
    failed_group, unverified_group = with_reasons("failed"), with_reasons("unverified")
    # Compare the totals exactly as printed, so rounding in any of them shows up here.
    printed = [Fraction(str(x["net_pnl"])) for x in
               (full["baseline"], full["validated"], failed_group, unverified_group)]
    difference = printed[0] - sum(printed[1:])  # A fraction is never rounded.
    report = {
        "features_sha256": checked["features_sha256"],
        "baseline": {"label": "ledger-valid P&L before provenance screening",
                     **full["baseline"]},
        "validated": {"label": "passed both the ledger checks and the provenance checks",
                      **full["validated"],
                      "trade_ids": [t["id"] for t in groups["validated"]]},
        "failed": failed_group,
        "unverified": unverified_group,
        "with_warnings": {
            "note": "overlaps the categories above; do not add it to them",
            **brief([t for t in trades if t["id"] in warned]),
            "trade_warnings": {tid: {"category": category[tid], "codes": found}
                               for tid, found in warned.items()}},
        "excluded_by_ledger_checks": excluded,
        "reconciliation": {
            "ledger_rows": len(rows), "excluded_rows": len(excluded),
            "baseline_trades": len(trades),
            "category_trades": sum(map(len, groups.values())),
            "net_pnl_difference": float(difference),
            "reconciled": len(rows) == len(excluded) + sum(map(len, groups.values()))
                and abs(difference) < Fraction(1, 200)},  # Equal to the cent.
        "findings": checked["findings"],
        "finding_counts": checked["finding_counts"],
        "limitations": [
            "Excluded rows have no trusted P&L, so none is totaled.",
            "Failed and unverified P&L is recalculated for reconciliation only.",
            "Validated P&L is not a corrected strategy result; fix the rule and rerun it.",
            "Only declared timestamps are checked; false or omitted declarations pass.",
        ],
    }
    return report, groups["validated"]

def audit(path, drop_best=5, bootstrap=0, confidence=0.95, seed=0, day_timezone="UTC",
          provenance=None):
    sha256, records = read_csv(path, REQUIRED)
    if not records:
        raise ValueError("the ledger has no trades")
    findings, trades, seen, rows = [], [], set(), []
    def issue(row, trade_id, code, message, severity="error"):
        findings.append(dict(row=row, trade_id=trade_id, code=code,
                             severity=severity, message=message))
    for i, row in records:
        tid = (row.get("trade_id") or "").strip()
        rows.append((i, tid))
        before = len(findings)
        # Before any other check, so a broken copy still marks the ID as repeated.
        if tid and tid in seen:
            issue(i, tid, "DUPLICATE_ID", "trade ID has already appeared")
        seen.add(tid)
        try:
            if None in row or any(row.get(k) is None for k in REQUIRED):
                raise ValueError("malformed CSV record")
            if not tid or not (row["symbol"] or "").strip():
                raise ValueError("trade_id and symbol are required")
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
            trades.append(dict(row=i, id=tid, entry=entry, exit=exit, net=net, fees=fees, risk=risk))
        except (ValueError, TypeError, AttributeError, OverflowError) as exc:
            issue(i, tid, "INVALID_RECORD", str(exc))
    # Do not count identified duplicate IDs at all, even if the first row appeared valid.
    duplicate_ids = {f["trade_id"] for f in findings if f["code"] == "DUPLICATE_ID"}
    trades = [t for t in trades if t["id"] not in duplicate_ids]
    result = {
        "sha256": sha256,
        **summarize(trades, drop_best),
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
    if provenance is not None:
        report, validated = screen(path, provenance, result["sha256"], rows, trades,
                                   findings, drop_best)
        if bootstrap:
            report["day_bootstrap"] = {
                "note": "These intervals do not test whether screening improves profitability.",
                "baseline": result["day_bootstrap"],
                "validated": day_bootstrap(validated, bootstrap, confidence, seed, day_timezone)}
        result["provenance"] = report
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
    p.add_argument("--provenance", type=Path, metavar="FEATURES_CSV",
                   help="also report totals split by feature provenance (off by default)")
    args = p.parse_args()
    if args.drop_best < 0:
        p.error("--drop-best must be nonnegative")
    try:
        result = audit(args.csv, args.drop_best, args.bootstrap, args.confidence,
                       args.seed, args.day_timezone, args.provenance)
        text = json.dumps(result, indent=2, allow_nan=False)
    except (OSError, ValueError, OverflowError) as exc:
        p.exit(2, f"Audit failed: {exc}\n")
    split = result.get("provenance")
    if split and not split["reconciliation"]["reconciled"]:
        r = split["reconciliation"]
        p.exit(2, "Audit failed: the provenance categories do not add up to the baseline "
                  f"({r['category_trades']} categorized + {r['excluded_rows']} excluded of {r['ledger_rows']} rows, "
                  f"net P&L difference {r['net_pnl_difference']:g}), so no totals are shown\n")
    print(text)
    found = result["findings"] + (split["findings"] if split else [])
    return int(any(f["severity"] == "error" for f in found)
               or bool(split and (split["failed"]["trades"] or split["unverified"]["trades"])))

if __name__ == "__main__":
    raise SystemExit(main())
