# OpenBacktestAudit

An early-stage, dependency-free Python toolkit for checking the integrity of closed-trade backtest ledgers. The goal is to make systematic research easier to reproduce and less prone to misleading results. This is a research utility, not a trading engine or investment recommendation.

## Quick start (Python 3.10+)

```sh
python3 audit.py examples/clean.csv --drop-best 1
python3 -m unittest discover -s tests -v
```

The included CSV is entirely synthetic. No market data, proprietary rules, actual trades or credentials are included.

## What it checks

- Duplicate trade IDs; malformed fields and nonfinite numbers.
- Declared input availability versus decision time; signal, entry and exit ordering.
- Long/short net P&L from quantity, multiplier and fees; reported P&L tolerance of one cent.
- Optional bid/ask completeness, crossed quotes and potentially optimistic fills.
- Realized wins, losses, net P&L, closed-trade drawdown, doubled fees and removing the best trades.
- SHA-256 of the input file for reproducibility.

Errors exclude affected trades from totals; duplicate IDs are excluded entirely. Warnings do not exclude trades. The CLI exits 1 if record errors exist, 2 for invalid input, 0 otherwise.

## Input schema

Required CSV columns: trade_id, symbol, side (long or short), data_asof, signal_time, entry_time, exit_time, entry_price, exit_price, quantity, multiplier, fees (total round trip in account currency). Timestamps must be ISO-8601 with an explicit offset. data_asof means the latest declared availability time of any signal input, **not** a candle's opening time.

Optional columns: reported_net, initial_risk (positive currency amount), entry_bid, entry_ask, exit_bid, exit_ask. Prices and quantity represent the same instrument/multiplier throughout each trade. All positions must be closed. Currency and P&L convention must be consistent across rows.

## Limitations

The tool cannot independently prove a model lacked lookahead, that the quote was fresh, that each fill was attainable, that sessions were complete, or that any rule is profitable. Drawdown is based on realized exits only and does not model intratrade exposure or margin. Optional R totals represent only trades with declared risk. No statistical significance or walk-forward performance is certified.

## Roadmap

- Validate timestamped feature provenance against candle end times.
- Cross-check fills with appropriately licensed, user-supplied quotes.
- Add whole-session bootstrap and walk-forward audit interfaces.
- Add overlap/exposure and missing-session coverage reports.

Feedback and reproducible synthetic test cases are welcome. Please do not submit brokerage records, API keys, restricted market data or confidential research.
