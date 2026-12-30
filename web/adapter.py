"""Runs audit.py and provenance.py for the web page and arranges what they print.

Python 3.10+, stdlib only. No check lives here. Every finding, total and interval comes from
the project's own command line programs, called through their main(). This file adds only:

- the sum of the file's own reported_net column, which audit.py compares but does not total;
- how many entry and exit prices came without a quote, because audit.py stays silent on those;
- fee levels other than the two that audit.py reports, on the straight line between them;
- plain-English explanations, and the text report.
"""
from __future__ import annotations

import contextlib
import csv
import io
import json
import math
import shlex
import sys

import audit
import provenance

FEE_LEVELS = (1, 1.5, 2, 3)

# code: (section, plain explanation). A code that is missing here is still shown, under "records".
CODES = {
    "FUTURE_DATA": ("lookahead", "The file says the trade used data from after its own signal."),
    "FUTURE_FEATURE": ("lookahead", "An input became available only after the signal."),
    "ASOF_UNDERSTATED": ("lookahead", "An input arrived later than the trade file's data_asof admits."),
    "AVAILABLE_BEFORE_CLOSE": ("lookahead", "A candle's value is declared available before the candle closed."),
    "EARLY_ENTRY": ("lookahead", "The trade was entered before its signal."),
    "INCOMPLETE_CANDLE": ("candles", "The signal used a candle that had not closed yet."),
    "BAR_LENGTH_MISMATCH": ("candles", "The candle is longer or shorter than declared."),
    "INVALID_BAR": ("candles", "The candle ends before it starts."),
    "OPTIMISTIC_FILL": ("fills", "The price is better than the quote offered at that moment."),
    "CROSSED_QUOTE": ("fills", "The bid is above the ask, so the quote cannot be right."),
    "INCOMPLETE_QUOTE": ("fills", "Only one side of the quote was given, so the price was not checked."),
    "PNL_MISMATCH": ("records", "The reported profit differs from the recalculated one."),
    "DUPLICATE_ID": ("records", "This trade ID appears more than once, so every copy is left out."),
    "EARLY_EXIT": ("records", "The exit is before the entry."),
    "SAME_TIMESTAMP": ("records", "Entry and exit share one timestamp, so their order is unknown."),
    "INVALID_RECORD": ("records", "The row could not be read."),
    "UNUSABLE_LEDGER_ROW": ("records", "The trade's times could not be used for the feature check."),
    "UNKNOWN_TRADE": ("records", "The feature file names a trade that is not in the trade file."),
    "DUPLICATE_FEATURE": ("records", "The same input is listed twice for this trade."),
    "MISSING_PROVENANCE": ("records", "No inputs are declared for this trade, so nothing was checked."),
}

# Codes whose message says more than the explanation above, such as which price or what was wrong.
DETAILED = {"OPTIMISTIC_FILL", "CROSSED_QUOTE", "INCOMPLETE_QUOTE", "INVALID_RECORD", "UNUSABLE_LEDGER_ROW"}


def command(program, argv):
    """Run a program's main() as the command line would. Returns its exit code and output."""
    name = program.__name__ + ".py"
    out, err, before = io.StringIO(), io.StringIO(), sys.argv
    sys.argv = [name, *argv]
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = program.main()
            except SystemExit as stop:
                code = stop.code
            except Exception as exc:  # The command line would stop with a traceback and exit code 1.
                code = 1
                out = io.StringIO()
                err.write(f"{type(exc).__name__}: {exc}\n")
    finally:
        sys.argv = before
    text = out.getvalue()
    return {"command": [name, *argv], "code": code, "out": text, "err": err.getvalue(),
            "result": json.loads(text) if text else None}


def describe(path):
    """Facts about the trade file itself, before any check. Unreadable amounts are counted."""
    rows = quoted = unquoted = given = unreadable = 0
    amounts = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows += 1
            text = (row.get("reported_net") or "").strip()
            if text:
                given += 1
                try:
                    amounts.append(audit.number(text))
                except ValueError:
                    unreadable += 1
            for leg in ("entry", "exit"):
                sides = [(row.get(f"{leg}_{side}") or "").strip() for side in ("bid", "ask")]
                quoted += all(sides)
                unquoted += not any(sides)
    return {"rows": rows, "reported_rows": len(amounts), "reported_unreadable": unreadable,
            "reported_total": math.fsum(amounts) if amounts else None,
            "prices": 2 * rows, "prices_with_quote": quoted, "prices_without_quote": unquoted}


def fee_test(totals):
    """Net P&L at several fee levels. Levels 1 and 2 are audit.py's own numbers."""
    if not totals["valid_trades"]:
        return None
    net, double = totals["net_pnl"], totals["double_fee_net"]
    fees = net - double
    known = {1: net, 2: double}
    levels = [{"times": k, "net": known.get(k, net - (k - 1) * fees)} for k in FEE_LEVELS]
    return {"fees": fees, "levels": levels,
            "break_even": 1 + net / fees if fees > 1e-9 and net > 0 else None}


def reasons(findings):
    """One line per different finding, with every row it was found on, so nothing is dropped.

    Two findings share a line only if code, feature, file and message are all the same.
    """
    kept = {}
    for f in findings:
        file = f.get("file", "ledger")
        section, plain = CODES.get(f["code"], ("records", f["message"]))
        line = kept.setdefault((f["code"], f.get("feature"), file, f["message"]), {
            "code": f["code"], "feature": f.get("feature"), "section": section, "severity": f["severity"],
            "plain": plain, "file": file, "rows": [], "message": f["message"],
            "detail": f["message"] if f["code"] in DETAILED else None})
        line["rows"].append(f["row"])
    return list(kept.values())


def arrange(result, checked, facts):
    """Group the programs' findings by trade. Categories are read from their output, not decided."""
    split = result.get("provenance")
    if split:
        failed, unverified = set(split["failed"]["trade_reasons"]), set(split["unverified"]["trade_reasons"])
    elif checked:
        failed, unverified = set(checked["trades_failed"]), set(checked["trades_unchecked"])
    else:
        failed, unverified = set(), set()

    def key(f):
        """("trade", ID), or ("row", file, number) without an ID. No ID can equal a row's key."""
        return ("trade", f["trade_id"]) if f["trade_id"] else ("row", f.get("file", "ledger"), f["row"])

    # Both programs report FUTURE_DATA for the same ledger row. That is one fact, shown once.
    known = {f["row"] for f in result["findings"] if f["code"] == "FUTURE_DATA"}
    found = result["findings"] + [
        f for f in (split or checked or {"findings": []})["findings"]
        if not (f["code"] == "FUTURE_DATA" and f["file"] == "ledger" and f["row"] in known)]
    excluded = {key(f) for f in result["findings"] if f["severity"] == "error"}

    groups = {}
    for f in found:
        groups.setdefault(key(f), []).append(f)
    trades = []
    for group, findings in groups.items():
        tid = group[1] if group[0] == "trade" else ""
        errors = any(f["severity"] == "error" for f in findings)
        status = ("excluded" if group in excluded else "failed" if tid and tid in failed
                  else "unverified" if tid and tid in unverified else "unmatched" if errors else "warning")
        trades.append({"id": tid, "status": status, "reasons": reasons(findings),
                       "rows": sorted({f["row"] for f in findings if f.get("file", "ledger") == "ledger"})})
    order = ["excluded", "failed", "unverified", "unmatched", "warning"]
    trades.sort(key=lambda t: order.index(t["status"]))  # Stable, so file order is kept.
    return {
        "trades": trades,
        "counts": {name: sum(t["status"] == name for t in trades) for name in order},
        "rows_excluded": facts["rows"] - result["valid_trades"],
        "sections": {name: sum(any(r["section"] == name for r in t["reasons"]) for t in trades)
                     for name in ("lookahead", "candles", "fills", "records")},
    }


def run(ledger, features=None, mode="findings", drop_best=5, bootstrap=10000, confidence=0.95,
        seed=0, day_timezone="UTC"):
    """Audit files that are already on disk. mode says how far provenance is used:

    "off"       the feature file is not read
    "findings"  provenance.py runs beside audit.py and lists failed and unverified trades
    "totals"    audit.py --provenance also splits the totals; needs an audit.py that has it
    """
    if mode not in ("off", "findings", "totals"):
        raise ValueError(f"unknown provenance mode: {mode}")
    if mode == "off":
        features = None
    argv = [str(ledger), "--drop-best", str(drop_best), "--bootstrap", str(bootstrap),
            "--confidence", str(confidence), "--seed", str(seed), "--day-timezone", day_timezone]
    if features and mode == "totals":
        argv += ["--provenance", str(features)]
    runs = [command(audit, argv)]
    if features and mode == "findings" and runs[0]["result"]:
        runs.append(command(provenance, [str(ledger), str(features)]))
    view = {"mode": mode, "features_given": bool(features), "runs": runs, "error": None}
    stopped = next((r for r in runs if r["result"] is None), None)
    if stopped:
        view["error"] = stopped["err"].strip() or "The audit stopped without a message."
        return view
    result = runs[0]["result"]
    checked = runs[1]["result"] if len(runs) > 1 else None
    split = result.get("provenance")
    facts = describe(ledger)
    view.update(input=facts, original=result, split=split, checked=checked,
                fees=fee_test(result), validated_fees=fee_test(split["validated"]) if split else None,
                **arrange(result, checked, facts))
    view["limitations"] = list(dict.fromkeys(
        result["limitations"] + (split or checked or {"limitations": []})["limitations"]))
    return view


def money(value):
    return "none" if value is None else f"{value:+,.2f}"


def one_line(text):
    """Keep text from a file on its own line, whatever it contains."""
    return "".join(c if c.isprintable() else "?" for c in str(text))


def shown_command(view, names):
    """The same commands with the visitor's own file names, to repeat the audit elsewhere."""
    return ["python3 " + " ".join(shlex.quote(one_line(names.get(a, a))) for a in r["command"])
            for r in view["runs"]]


FILL_LIMIT = ("CANNOT VERIFY: these checks compare declared prices with declared quotes. They cannot "
              "establish that a fill was legitimate, that the quote was fresh, or that the size was available.")
FUTURE_LIMIT = ("CANNOT VERIFY: these checks read declared times only. They cannot detect future data "
                "that the files do not declare, or that leaked in inside a calculation.")


def report(view, names, version, made_at):
    """The downloadable report as plain text."""
    out = ["OpenBacktestAudit report", "=" * 24, "",
           f"Made: {made_at}", f"Program version: {version}",
           "Made in a web browser from the project's own Python files.", ""]
    result = view["original"]
    out += ["FILES", f"Trades: {one_line(names['trades.csv'])}", f"  SHA-256 {result['sha256']}"]
    extra = view["split"] or view["checked"]
    if extra:
        out += [f"Features: {one_line(names['features.csv'])}", f"  SHA-256 {extra['features_sha256']}"]
    else:
        out += ["Features: none given, so no trade is validated"]

    facts, counts = view["input"], view["counts"]
    out += ["", "PROFIT AND LOSS (account currency)",
            f"Reported in the file: {money(facts['reported_total'])}"
            f" ({facts['reported_rows']} of {facts['rows']} rows give an amount; not checked)",
            f"Original, recalculated: {money(result['net_pnl'])} ({result['valid_trades']} trades; "
            f"{view['rows_excluded']} rows left out by the trade-file checks)"]
    if view["split"]:
        s = view["split"]
        out += [f"  Failed the feature check: {money(s['failed']['net_pnl'])} ({s['failed']['trades']} trades)",
                f"  Unverified: {money(s['unverified']['net_pnl'])} ({s['unverified']['trades']} trades)",
                f"Validated: {money(s['validated']['net_pnl'])} ({s['validated']['valid_trades']} trades)",
                "Validated means that the declared times passed. It is not a corrected strategy result."]
    elif view["checked"]:
        out += ["Validated: not shown. The totals by feature check are waiting for review.",
                f"  Failed trades: {counts['failed']}. Unverified trades: {counts['unverified']}."]
    else:
        out += ["Validated: none. Without a feature file every trade is unverified."]

    def performance(title, totals, boot, fees):
        lines = ["", title]
        if not totals["valid_trades"]:
            return lines + ["No trades."]
        lines += [f"Win rate: {totals['win_rate']:.1%} ({totals['wins']} won, {totals['losses']} lost, "
                  f"{totals['flat']} flat)",
                  f"Largest closed-trade drawdown: {totals['closed_trade_drawdown']:,.2f}",
                  f"Worst trade: {money(totals['worst_trade'])}",
                  f"Without the best {totals['without_best_n']} trades: {money(totals['without_best_net'])}"]
        lines += [f"Net with fees x{x['times']:g}: {money(x['net'])}" for x in fees["levels"]]
        if fees["break_even"]:
            lines += [f"Profit is gone when fees reach {fees['break_even']:.2f} times the stated ones."]
        if boot:
            for key, label in (("mean_net_per_trade", "Average per trade"), ("mean_net_per_day", "Average per day")):
                span = boot[key + "_interval"]
                lines += [f"{label}: {money(boot[key])}" + (
                    f", {boot['confidence']:.0%} interval {money(span[0])} to {money(span[1])}" if span else
                    ", no interval")]
            lines += [f"  from {boot['resamples']} redraws of {boot['days_with_trades']} whole days "
                      f"({one_line(boot['day_timezone'])}, seed {boot['seed']})"]
            lines += [f"  Warning: {w}" for w in boot["warnings"]]
        return lines

    out += performance("ORIGINAL RESULT", result, result.get("day_bootstrap"), view["fees"])
    if view["split"]:
        boot = view["split"].get("day_bootstrap")
        out += performance("VALIDATED TRADES ONLY", view["split"]["validated"],
                           boot and boot["validated"], view["validated_fees"])

    out += ["", "TRADES TO LOOK AT"]
    names_of = {"excluded": "LEFT OUT", "failed": "FAILED", "unverified": "UNVERIFIED",
                "unmatched": "NOT IN TRADE FILE", "warning": "WARNING"}
    for t in view["trades"]:
        rows = ", ".join(map(str, t["rows"]))
        out += [f"[{names_of[t['status']]}] {one_line(t['id']) or '(no trade ID)'}" + (f" (row {rows})" if rows else "")]
        out += [f"    {r['code']}: {r['plain']}" + (f" Input: {one_line(r['feature'])}." if r["feature"] else "")
                + (f" ({one_line(r['detail'])})" if r["detail"] else "")
                + (f" [feature file row {', '.join(map(str, r['rows']))}]" if r["file"] == "features" else "")
                for r in t["reasons"]]
    if not view["trades"]:
        out += ["None."]
    if not view["features_given"]:
        out += ["Every trade in the original total is unverified, because no feature file was given."]
    out += ["", "WHAT THIS CANNOT TELL YOU", FUTURE_LIMIT, FILL_LIMIT,
            f"{facts['prices_without_quote']} of {facts['prices']} entry and exit prices had no quote and were not compared."]
    out += [f"- {x}" for x in view["limitations"]]
    out += ["", "REPEAT IT ON YOUR OWN COMPUTER", *shown_command(view, names), ""]
    return "\n".join(out)
