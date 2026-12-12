# Backtesting (Part 4)

Real historical data only. The runner refuses to start without data and never generates candles.

Per asset, put two files in one folder:
- NAME.csv: columns open_time,open,high,low,close (1-minute candles, epoch seconds or ISO-8601 with timezone, UTC)
- NAME.meta.json: {"provider": "...", "data_kind": "quotex_otc | forex_spot | other", "asset": "...", "payout": 0.85, "notes": ["..."]}  (payout and notes are optional)

Label the data honestly: ordinary forex data must be forex_spot, never quotex_otc.

Run from backend/signal_engine:  python -m backtest.run_backtest --data-dir DATA --out reports/run1

Outputs: backtest_report.md, backtest_results.json, test_trades.csv

Method: chronological train/test split, parameters chosen on the train window only, test window evaluated once,
walk-forward folds inside the test window, per-asset / per-session / per-condition breakdowns.
Entry price = open of the planned entry candle; expiry price = close of the candle ending at expiry (120 s).
Missing candles give UNVERIFIED, never a guessed result.
