# OpenBacktestAudit

An early-stage, dependency-free Python toolkit for checking the integrity of closed-trade backtest ledgers. The goal is to make systematic research easier to reproduce and less prone to misleading results. This is a research utility, not a trading engine or investment recommendation.

## Quick start

You need Python 3.10 or newer and nothing else. Get the code with git, or with **Code > Download ZIP** on GitHub:

```sh
git clone https://github.com/longphuoctran/OpenBacktestAudit.git
cd OpenBacktestAudit
python3 audit.py examples/clean.csv --drop-best 1
```

On Windows, type `py` instead of `python3`. The audit prints JSON. For this example it shows two valid trades, a `net_pnl` of 5 (it may print as 5.000000000000057) and an empty `findings` list, because nothing is wrong with the file.

Then try the other checks on the examples:

```sh
python3 audit.py examples/same_day_trades.csv --bootstrap 10000                   # how much could be luck
python3 provenance.py examples/clean.csv examples/features_lookahead.csv          # finds lookahead, exits 1
```

For your own trades, make a CSV with the columns under [Input schema](#input-schema) and run `python3 audit.py my_trades.csv`. Look at `findings` before you look at the profit: each one names the row, the trade and the reason.

To run the project's tests: `python3 -m unittest discover -s tests`.

The included CSVs are entirely synthetic. No market data, proprietary rules, actual trades or credentials are included.

## Try it in a browser

`web/` holds the "Try OpenBacktestAudit" page. It runs the Python files of this repository inside the visitor's browser and shows the result as a dashboard with a downloadable report. Trade files are not uploaded.

```sh
python3 web/build.py                       # makes _site/, downloads Python for the browser once
python3 -m http.server --directory _site   # then open http://localhost:8000
node web/check_node.mjs                    # optional: compares the page's Python with the command line
```

[web/README.md](web/README.md) explains how each number is worked out, what the page loads, how to publish it and what it cannot show.

## What it checks

- Duplicate trade IDs; malformed fields and nonfinite numbers.
- Declared input availability versus decision time; signal, entry and exit ordering.
- Long/short net P&L from quantity, multiplier and fees; reported P&L tolerance of one cent.
- Optional bid/ask completeness, crossed quotes and potentially optimistic fills.
- Realized wins, losses, net P&L, closed-trade drawdown, doubled fees and removing the best trades.
- Optional whole-day bootstrap confidence intervals for mean net P&L per trade and per day.
- SHA-256 of the input file for reproducibility.

Errors exclude affected trades from totals; duplicate IDs are excluded entirely. Warnings do not exclude trades. The CLI exits 1 if record errors exist, 2 for invalid input, 0 otherwise.

## Input schema

Required CSV columns: trade_id, symbol, side (long or short), data_asof, signal_time, entry_time, exit_time, entry_price, exit_price, quantity, multiplier, fees (total round trip in account currency). Timestamps must be ISO-8601 with an explicit offset. data_asof means the latest declared availability time of any signal input, **not** a candle's opening time.

Optional columns: reported_net, initial_risk (positive currency amount), entry_bid, entry_ask, exit_bid, exit_ask. Prices and quantity represent the same instrument/multiplier throughout each trade. All positions must be closed. Currency and P&L convention must be consistent across rows.

Put each trade on one line. A file is refused (exit code 2) if it has no trades, if a quote is not closed properly, or if a field contains a line break, because a stray quote can hide the rows after it. The same applies to feature files, except that one without rows leaves every trade unverified. A row with too few or too many fields is an error for that row.

## Whole-day bootstrap intervals

`--bootstrap N` adds a `day_bootstrap` section that shows how much the average result could move by chance. It draws whole days at random, with replacement, until it has as many days as the ledger, computes the average, repeats this N times (at least 1000) and reports the middle 95% of those averages. Output is unchanged when the option is left out.

Trades on one day often win or lose together because they share one market. Drawing whole days keeps them together, so ten similar trades on one day are not counted as ten independent pieces of evidence.

`examples/same_day_trades.csv` shows the difference. Its 40 days hold three trades each that share a daily move, and it was chosen for this illustration. The average is +2.85 per trade. Drawing single trades would give an interval above zero, while the whole-day interval runs from about -0.4 to +5.9, so this ledger alone does not rule out an average of zero.

- **Day:** the calendar date of the trade's exit, when its P&L is realized. The default is UTC; set another zone with `--day-timezone America/New_York`. Sessions that cross midnight in that zone are split. On Windows, zones other than UTC may need the `tzdata` package.
- **Repeatable:** the same file, options and `--seed` (default 0) give the same interval.
- **Level:** `--confidence 0.90` changes the default of 0.95.
- **Warnings:** the output flags fewer than 30 days with trades and trades held past their entry day. No interval is given for fewer than two days.

The interval assumes that days are independent and that future days resemble past ones. It does not model streaks across days, count days without trades, include excluded rows, or correct for trying many strategies and reporting the best. An interval above zero is not proof of an edge. With few days, percentile intervals tend to be too narrow.

## Feature provenance check

`provenance.py` checks each signal's inputs against candle close and availability times:

```sh
python3 provenance.py examples/clean.csv examples/features_clean.csv
python3 provenance.py examples/clean.csv examples/features_lookahead.csv  # exits 1
```

The features CSV has one row per feature and candle used by a trade. Required columns: trade_id, feature, available_at, bar_start, bar_end. Leave both bar columns blank for inputs without a candle, such as a scheduled release. Optional: bar_seconds. Timestamps need an explicit offset.

| Code | Meaning |
|---|---|
| INCOMPLETE_CANDLE | The candle closed after the signal |
| FUTURE_FEATURE | The feature became available after the signal |
| AVAILABLE_BEFORE_CLOSE | Declared availability is earlier than the candle's close |
| FUTURE_DATA | The ledger's data_asof is after the signal, as in `audit.py` |
| ASOF_UNDERSTATED | The feature arrived after the ledger's data_asof |
| MISSING_PROVENANCE | The trade has no feature rows, so it was not checked |
| BAR_LENGTH_MISMATCH | Warning: candle length differs from bar_seconds |

Other errors cover invalid or duplicate rows, unknown trades and unusable ledger rows. Availability exactly at the signal time passes. Exit codes match `audit.py`. The check reads declared timestamps only: it cannot detect false declarations, omitted features or leakage inside a calculation, and it does not change the P&L totals.

## Totals split by provenance

`audit.py --provenance` runs both checks and shows how much of the result rests on trades that passed:

```sh
python3 audit.py examples/mixed_ledger.csv --provenance examples/mixed_features.csv  # exits 1
```

| Category in the synthetic example | Trades | Net P&L |
|---|---:|---:|
| Baseline: ledger-valid P&L before provenance screening | 5 | +85 |
| Validated: passed both checks | 3 | +19 |
| Failed: at least one provenance error | 1 | +58 |
| Unverified: no feature rows | 1 | +8 |

The last three add up to the baseline. `reconciliation` compares the totals as printed, and the comparison itself is exact. If a row is missing or the difference is half a cent or more, the audit stops with exit code 2 and an error, and prints no totals. This can happen with very large amounts, because totals are printed with about 16 digits. A trade that both fails and lacks features counts as failed. Trades with warnings stay in their category and are also listed under `with_warnings`, so do not add that line to the others.

Rows that fail the ledger checks are listed with their reasons under `excluded_by_ledger_checks`. Their P&L is not totaled.

With `--bootstrap N`, the section also holds separate intervals for baseline and validated trades, using the same settings. They do not test whether screening improves profitability.

Any failed or unverified trade gives exit code 1, and unreadable input or categories that do not add up give 2. Without `--provenance`, the output has no such section. Validated P&L is not a corrected strategy result: a failed trade usually means the rule needs fixing and the backtest rerunning.

## Limitations

The tool cannot independently prove a model lacked lookahead, that the quote was fresh, that each fill was attainable, that sessions were complete, or that any rule is profitable. No statistical significance or walk-forward performance is certified.

- **Declared data only:** every check compares what the files say. False or missing declarations pass unnoticed, and prices without a quote are not checked.
- **Closed trades only:** drawdown is based on realized exits and does not model intratrade exposure or margin. Optional R totals represent only trades with declared risk.
- **Totals and features:** trades that fail `provenance.py`, or that it could not check, stay in the main totals of `audit.py`. Add `--provenance` to see the totals split.
- **Luck:** the bootstrap treats days as independent and does not correct for trying many strategies.
- **Files:** CSV with commas, in UTF-8. Broker exports often lack signal and data times, so those columns have to come from your backtest.
- **Platforms:** pull requests are tested on Linux with Python 3.10 to 3.14. Windows and macOS are not tested automatically.
- **Early stage:** options and output fields may still change.

## Roadmap

- Cross-check fills with appropriately licensed, user-supplied quotes.
- Add walk-forward audit interfaces and multiple-testing adjustments.
- Support session dates that cross midnight in the whole-day bootstrap.
- Add overlap/exposure and missing-session coverage reports.

Feedback and reproducible synthetic test cases are welcome. Please do not submit brokerage records, API keys, restricted market data or confidential research.
