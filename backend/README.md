# Price-action backend (Part 2)

Raw OHLC structure analysis only: no indicators and no trade signals yet. The live bot (`../otcbot`) is unchanged.

```
cd backend
pip install -r requirements.txt
cp .env.example .env
alembic upgrade head
uvicorn app.main:app --reload
pytest
```

- `app/price_action`: candles, swings, HH/HL/LH/LL, BOS/CHOCH, zones, sweeps, displacement, retests, strength, classification, sideways
- `app/db`, `migrations`: `pa_` tables only (legacy tables untouched)
- `app/market_data`: provider interface (real Quotex adapter is Part 3)
- `app/telegram`: send-only client
- API: `GET /health`, `POST /analyze`
