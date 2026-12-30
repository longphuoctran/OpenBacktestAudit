"""Check that every signal used only completed candles and available features.

Python 3.10+, stdlib only. Compares a feature provenance CSV with a trade ledger.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from collections import Counter
from pathlib import Path

from audit import number, timestamp

LEDGER_REQUIRED = {"trade_id", "data_asof", "signal_time"}
FEATURE_REQUIRED = {"trade_id", "feature", "available_at", "bar_start", "bar_end"}


def read_csv(path, required):
    """Return (sha256, rows). Hash and rows come from the same bytes."""
    raw = Path(path).read_bytes()
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
    headers = reader.fieldnames or []
    missing = required - set(headers)
    if missing or len(headers) != len(set(headers)):
        raise ValueError(f"{path}: missing required columns or repeated headers: "
                         + ", ".join(sorted(missing)))
    return hashlib.sha256(raw).hexdigest(), list(enumerate(reader, 2))


def audit_provenance(ledger_path, features_path):
    ledger_hash, ledger_rows = read_csv(ledger_path, LEDGER_REQUIRED)
    features_hash, feature_rows = read_csv(features_path, FEATURE_REQUIRED)
    findings = []

    def issue(file, row, trade_id, feature, code, message, severity="error"):
        findings.append(dict(file=file, row=row, trade_id=trade_id, feature=feature,
                             code=code, severity=severity, message=message))

    ids = Counter((row.get("trade_id") or "").strip() for _, row in ledger_rows)
    decisions = {}
    for i, row in ledger_rows:
        tid = (row.get("trade_id") or "").strip()
        try:
            if None in row or any(row.get(k) is None for k in LEDGER_REQUIRED):
                raise ValueError("malformed CSV record")
            if not tid:
                raise ValueError("trade_id is required")
            if ids[tid] > 1:
                raise ValueError("trade ID is repeated, so its decision time is ambiguous")
            signal, asof = timestamp(row["signal_time"]), timestamp(row["data_asof"])
            decisions[tid] = (signal, asof)
            if asof > signal:
                issue("ledger", i, tid, None, "FUTURE_DATA",
                      "ledger's data_asof is after the signal time")
        except (ValueError, OverflowError) as exc:
            issue("ledger", i, tid, None, "UNUSABLE_LEDGER_ROW", str(exc))

    covered, seen = set(), set()
    for i, row in feature_rows:
        tid = (row.get("trade_id") or "").strip()
        name = (row.get("feature") or "").strip()

        def flag(code, message, severity="error"):
            issue("features", i, tid, name, code, message, severity)

        try:
            if None in row or any(row.get(k) is None for k in FEATURE_REQUIRED):
                raise ValueError("malformed CSV record")
            if not tid or not name:
                raise ValueError("trade_id and feature are required")
            if tid not in ids:
                flag("UNKNOWN_TRADE", "trade ID is not in the ledger")
                continue
            covered.add(tid)
            available = timestamp(row["available_at"])
            start_text, end_text = row["bar_start"].strip(), row["bar_end"].strip()
            if bool(start_text) != bool(end_text):
                raise ValueError("give both bar_start and bar_end, or neither")
            start = timestamp(start_text) if start_text else None
            end = timestamp(end_text) if end_text else None
            declared = (row.get("bar_seconds") or "").strip()
            seconds = number(declared, 0) if declared else None
            if seconds is not None and (seconds == 0 or start is None):
                raise ValueError("bar_seconds must be positive and needs bar times")

            key = (tid, name, start)
            if key in seen:
                flag("DUPLICATE_FEATURE", "same trade, feature and bar already appeared")
            seen.add(key)

            if start is not None:
                if end <= start:
                    flag("INVALID_BAR", "bar_end must be after bar_start")
                elif seconds is not None and (end - start).total_seconds() != seconds:
                    flag("BAR_LENGTH_MISMATCH",
                         "bar length differs from bar_seconds; check for open-time labels "
                         "or a shortened session", "warning")
                if available < end:
                    flag("AVAILABLE_BEFORE_CLOSE",
                         "feature is declared available before its candle closed")
            if tid not in decisions:
                continue  # Already reported as UNUSABLE_LEDGER_ROW.
            signal, asof = decisions[tid]
            if end is not None and end > signal:
                flag("INCOMPLETE_CANDLE", "candle had not closed at the signal time")
            if available > signal:
                flag("FUTURE_FEATURE", "feature became available after the signal time")
            if available > asof:
                flag("ASOF_UNDERSTATED",
                     "feature became available after the ledger's data_asof")
        except (ValueError, OverflowError) as exc:
            flag("INVALID_RECORD", str(exc))

    for i, row in ledger_rows:
        tid = (row.get("trade_id") or "").strip()
        if tid in decisions and tid not in covered:
            issue("ledger", i, tid, None, "MISSING_PROVENANCE",
                  "no feature rows, so this trade was not checked")

    # A trade with a known error is failed, even if its features are also missing.
    failed = {f["trade_id"] for f in findings
              if f["severity"] == "error" and f["code"] != "MISSING_PROVENANCE"}
    unchecked = {f["trade_id"] for f in findings if f["code"] == "MISSING_PROVENANCE"} - failed
    return {
        "ledger_sha256": ledger_hash,
        "features_sha256": features_hash,
        "ledger_rows": len(ledger_rows),
        "feature_rows": len(feature_rows),
        "trades_passed": sorted(set(decisions) - failed - unchecked),
        "trades_failed": sorted(set(ids) & failed),
        "trades_unchecked": sorted(unchecked),
        "findings": findings,
        "finding_counts": dict(Counter(f["code"] for f in findings)),
        "limitations": [
            "Only declared timestamps are checked; false or omitted declarations pass.",
            "Feature values are not recomputed, so leakage inside a calculation is not seen.",
            "Later data revisions and full-sample normalization are not detected.",
            "Findings do not change the P&L totals reported by audit.py.",
        ],
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("ledger", type=Path)
    p.add_argument("features", type=Path)
    args = p.parse_args()
    try:
        result = audit_provenance(args.ledger, args.features)
    except (OSError, ValueError, csv.Error) as exc:
        p.exit(2, f"Audit failed: {exc}\n")
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(any(f["severity"] == "error" for f in result["findings"]))


if __name__ == "__main__":
    raise SystemExit(main())
