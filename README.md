# trading_system-v1.0.1

Offline, single-asset backtester for Python 3.13. Uses only the standard library.
This is a new reference implementation. The original repository contained only a title and description.
There is no broker connection, live data feed, or real order submission.

## Run from the repository root

```sh
python trading.py example.csv
python trading.py example.csv --fast 2 --slow 4 --cash 5000 --allocation 20 --fee 1 --slippage 5 --max-loss 10 > report.json
python -m unittest -v
```

On Windows, replace `python` with `py -3.13`. The example is synthetic.
Input is UTF-8 CSV with exactly `date,open,close`. Use strictly increasing ISO dates
and positive prices with at most two decimal places. Supply consistent data for one instrument.
Missing sessions are skipped. Use more rows than the slow window.

## Python input requirements

Pass a date-ordered sequence of `Bar` objects to `simulate`. Use `datetime.date`
for each day. Supply money as integers, decimal strings or `Decimal` values in
increments of 0.01 up to 1 billion. Prices and initial cash must be positive.
Fees may be zero. Use whole numbers for windows, percentages (1–100) and
slippage (0–9999 basis points). Invalid inputs raise `ValueError`.

## Simulation rules

* After each close, target a long position when the trailing fast mean (3 bars)
  exceeds the slow mean (5 bars). Otherwise target cash. Warm-up stays flat.
* Trade on the next row's open. Buy whole units using at most 25% of available
  cash including fees. No shorting, borrowing for purchases, or rebalancing.
  A purchase too small for one unit is skipped. Sell the entire position on exit.
* Default starting cash is 10,000. Each fill costs 1 plus adverse price slippage
  of 5 basis points (0.05%). Calculations retain fractional cents after slippage.
* At a closing drawdown of 10% from peak equity, target cash permanently.
  Exit at the next open if available. Gaps can exceed the threshold.
  Fees on a severely impaired position can leave a negative cash balance.
* The JSON report includes signed fill quantities, daily balances, closing equity,
  percentage returns and peak drawdown, halt state and next target. Decimal values
  are strings. Open positions are marked at the final close without a forced exit.

The example assumes full fills and ignores volume, taxes, dividends, splits and
intraday price paths. The parameters illustrate program behavior. Validate any
strategy separately using representative data and out-of-sample tests.

## Review

GitHub Actions runs the unit tests and sample command on pushes and pull requests.
For the default sample expect two fills, zero remaining units and 9811.677 cash.
