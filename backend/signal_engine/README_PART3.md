# Part 3 - Price Action engines + Master Signal Engine

Signal generation only. No Quotex execution, no martingale, no recovery trading, no stake escalation.

Layout
- `engines/common.py` - Candle model, swings, structure, candle validation (stale/missing/duplicate/incomplete)
- `engines/trend_engine.py`, `breakout_engine.py`, `reversal_engine.py`, `time_movement_engine.py`
- `master_signal_engine.py` - confluence, HTF check, conflicts, sideways rejection, scoring, dedupe,
  entry-time revalidation, decision log
- `tests/` - deterministic synthetic OHLC fixtures (NOT market data; no profitability claim)

Integration
```python
from engines.common import candles_from_dicts
from master_signal_engine import MasterSignalEngine
m = MasterSignalEngine()
sig = m.generate_signal("EURUSD-OTC", candles_from_dicts(rows_1m), candles_from_dicts(rows_5m), now_utc)
# send the advance notice now; at sig["planned_entry_time"] call:
final = m.revalidate_at_entry(sig, fresh_1m, fresh_5m, now_utc)   # CONFIRMED_AT_ENTRY or CANCELLED
```
Candle timestamps are candle OPEN times (UTC, tz-aware). `score` is an internal setup-quality rating,
not a probability of winning. All thresholds are untuned defaults.
