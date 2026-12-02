# OTC BOT — Quotex OTC + OTCharts

Standalone Telegram signal bot (Quotex OTC 1-minute candles via OTCharts, 2-minute expiry).

## Deploy on Render (Docker web service, free)
- Runtime: Docker, Dockerfile path `./Dockerfile`
- Env vars: `TELEGRAM_BOT_TOKEN`, `ADMIN_CHAT_IDS`, `OTCHARTS_API_KEY`
- Optional: `OTC_PAIRS` (comma-separated, e.g. `EURUSD_otc,GBPUSD_otc`), `MIN_SCORE`, `SCAN_SECONDS`, `UTC_OFFSET_MIN`, `TZ_LABEL`
- The bot opens a small HTTP health port (`PORT`) and self-pings `RENDER_EXTERNAL_URL` so the free instance stays awake.

Rule-based signals only; no guarantee of profit. No auto-trading.
