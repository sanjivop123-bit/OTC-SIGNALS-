# OTC SIGNAL — Quotex OTC Telegram signal bot

Read-only market data from [A11ksa/API-Quotex](https://github.com/A11ksa/API-Quotex). The bot **never places orders**.

* 1M entry analysis, 5M + 15M confirmation, fixed **2-minute** expiry
* Indicators: EMA 9/21/50, RSI 14, MACD, ADX, ATR, S/R, engulfing / pin bar, false-breakout + volatility filters
* Score out of 6 (default minimum 5). Conflicts, stale data, low payout, sideways market => WAIT (no signal)
* Result tracker (entry open vs expiry close, from candle data), PostgreSQL/SQLite storage, backtester, admin commands

## Environment variables
| Name | Purpose |
|---|---|
| TELEGRAM_BOT_TOKEN | Telegram bot token |
| ADMIN_CHAT_IDS | comma-separated admin chat IDs |
| QX_SSID | Quotex session id (token or full `42["authorization",{...}]` string) |
| QX_DEMO | `1` (default) if the SSID belongs to the demo account |
| DATABASE_URL | Render PostgreSQL URL (optional; SQLite fallback is lost on restart) |
| MIN_SCORE / MIN_PAYOUT / ADX_MIN / COOLDOWN_SEC | optional tuning |

Playwright login cannot run on the headless Render image: get the SSID once on a normal computer
(`api_quotex.get_ssid`) and paste it into `QX_SSID`. Refresh it when it expires.

## Commands
User: `/start /stop /stats /history /status`
Admin: `/engine on|off /assets /enable SYM /disable SYM /backtest SYM /users /ban ID /unban ID /errors /why`

## Tests
`pip install pytest && pytest -q tests` (synthetic candles, logic only).

No signal is guaranteed. Win rates must come from verified results (`/stats`, `/backtest`), never from promises.
