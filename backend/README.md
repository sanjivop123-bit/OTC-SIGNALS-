# Price-action backend (Part 2)

Raw OHLC structure analysis only: no indicators and no trade signals yet. The live bot (`../otcbot`) and the
Render production service are unchanged.

```
cd backend
pip install -r requirements.txt
cp .env.example .env
alembic upgrade head
uvicorn app.main:app --reload
pytest
```

## Layout
- `app/price_action`: candles, swings, HH/HL/LH/LL, BOS/CHOCH, zones, sweeps, displacement, retests, strength, classification, sideways
- `app/db`, `migrations`: `pa_` tables only (legacy tables untouched); Alembic version table is `pa_alembic_version`
- `app/market_data`: provider interface (real Quotex adapter is Part 3)
- `app/telegram`: send-only client (no polling yet)
- API: `GET /health`, `POST /analyze` (body: `candles` [`ts,o,h,l,c`], optional `interval_sec`, `now`)

## Configuration (`.env`, see `.env.example`)
`DATABASE_URL` (empty = local SQLite; `postgres://` / `postgresql://` are converted to `postgresql+asyncpg://`),
`TELEGRAM_BOT_TOKEN`, `ADMIN_CHAT_IDS` (comma separated), `HTTP_*` timeouts/retries, `TIMEFRAME_SEC`, `MIN_CANDLES`, `LOG_LEVEL`.

## Design notes
- A candle is *completed* only when `ts + interval <= now`; pass `now` to drop the forming candle.
- Swings are confirmed fractals (default 2 left / 2 right). BOS/CHOCH use candle **closes**, never wicks alone.
- Zone, retest and sideways tolerances are fractions of the analysed window's high-low span.
- "Large candle" (displacement, strength, speed) means large relative to the median raw candle body of the
  previous candles. This is a size comparison of raw candles, not a volatility indicator.
- Output describes structure only; scores are not win probabilities.

## Tested
`pytest` covers every module, the API, the repository, the mocked Telegram client and the Alembic migration
(SQLite). The migration and repository were also checked manually against PostgreSQL 17.
