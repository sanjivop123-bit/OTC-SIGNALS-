# OTC Signal Bot - Part 1 Audit

Baseline: `main` @ `ef5fc7f` (2026-12-10). Backup branch: `backup/pre-price-action-migration`. Work branch: `migration/price-action`. No code, DB or Render config was changed. No secrets were read or recorded (env var NAMES only).

**Audit depth:** full file tree; full text of run.py, config.py, render.yaml, Dockerfile, requirements.txt, .env.example; docstrings, imports, table DDL and indicator-keyword scans of all other modules. Function bodies of engine/analysis/telegram_app/tickfeed were NOT read line by line; items marked (verify) need that in Part 2. Live Render env values and the live database were NOT inspected.

## 1. Existing architecture
- Language/runtime: Python 3.11 (Dockerfile python:3.11-slim). Framework: python-telegram-bot 21.6 (long polling) + asyncio. No web framework; a stdlib `http.server` thread serves `/` and `/health`.
- Entry: `run.py` -> starts health server, optional self keep-alive ping every 10 min (RENDER_EXTERNAL_URL), then monkey-patches modules at startup (`trend_tuning.apply()`, `result_view.apply()`, `trend_results.install()`, `diag.apply()`) and runs `App().build().run_polling()`.
- Pipeline: Quotex feed (`market.py`, `tickfeed.py`) -> scanner/publisher/2-min result tracker (`engine.py`) -> analysis (`strategy.py`, `analysis.py`, `duel.py`, `lab.py`) -> `formatter.py`/`card.py`/`chart.py` -> Telegram (`telegram_app.py`). A second signal stream lives in `trend_engine.py`.
- Scheduler: none (no APScheduler/cron). Background work = asyncio tasks plus threads (scan loop on closed 1M candles, keep-alive thread).
- Signals use a fixed 120 s expiry (`config.EXPIRY_SEC`). Results are decided by candle price comparison, not broker settlement.

## 2. File inventory and verdict
| File | Role | Indicators? | Verdict |
|---|---|---|---|
| otcbot/indicators.py | EMA/RSI/MACD/ADX/ATR | yes | REMOVE (last) |
| otcbot/analysis.py | Engine V2: structure+SMC+momentum+Bollinger+MTF | yes | REMOVE |
| otcbot/strategy.py | MTF scoring using ind.* | yes | REMOVE |
| otcbot/duel.py | Bull-vs-bear vote of indicators | yes | REMOVE |
| otcbot/lab.py | Indicator accuracy lab | yes | REMOVE (keep idea: per-engine accuracy lab) |
| otcbot/trend_engine.py | 2nd stream: indicators + trend | yes | REMOVE/REPLACE |
| otcbot/trend_tuning.py, trend_results.py, result_view.py | monkey-patch layers on trend stream | likely | REMOVE after engine replaced (verify) |
| otcbot/engine.py | scanner + publisher + result tracker; mentions ADX/RSI, imports strategy/analysis/lab | partly | REWRITE (keep tracking logic) |
| otcbot/pa_engine.py | PA engines, shadow mode; docstring forbids indicators (keyword hits are likely docstring only - verify) | no | DUPLICATE |
| otcbot/price_action.py | PA engines (trend, breakout, reversal, time/movement) + master + shadow tracker; zero indicator keywords | no | BASE for Part 2 (best candidate) |
| otcbot/market.py | read-only Quotex candles | no | REUSE (behind a provider interface) |
| otcbot/tickfeed.py | live tick -> 1M candles | no | REUSE |
| otcbot/ticks.py | tick helpers | no | REUSE (verify) |
| otcbot/store.py | asyncpg/SQLite + migrations | no | REUSE, extend by migration only |
| otcbot/config.py | env config | ADX_MIN | REUSE, drop ADX_MIN |
| otcbot/telegram_app.py, formatter.py, card.py, chart.py | Telegram UI/cards/charts | no | REUSE, adapt text |
| otcbot/backtest.py | backtests | verify | REUSE if indicator-free (verify) |
| otcbot/diag.py | /assets diagnostic | no | REUSE |
| tools/get_ssid.py | helper to obtain Quotex session | no | KEEP, document risk |
| tests/test_core.py, test_price_action.py | tests | core likely tests indicators | UPDATE |

Two parallel PA implementations (`pa_engine.py` + `price_action.py`) must be merged into one package. `price_action.py` is already wired as shadow mode via `trend_engine.py` (imports `price_action as _pa`).

## 3. Routes, jobs, tables, env
- HTTP routes: `GET /` (text), `GET /health` (JSON: ok, quotex_connected, otc_open, engine_on). No other API. HEAD returns 200.
- Telegram commands: not enumerated (handlers use a registration pattern my scan did not match) - list them in Part 2 (verify). Known from code: /token (admin updates Quotex SSID), /result, /assets.
- Background jobs: Quotex connect/reconnect loop (15 s retry), scan on each closed 1M candle, 2-min result tracker, keep-alive thread, tick->candle builder.
- DB tables (store.py, versioned): `users`, `settings`, `signals`, `errors`, `backtests`, `schema_version`. PostgreSQL via asyncpg when DATABASE_URL set, otherwise SQLite fallback (ephemeral on Render - data lost on redeploy if DATABASE_URL is unset). Live schema/data not inspected.
- Env var names: TELEGRAM_BOT_TOKEN, ADMIN_CHAT_IDS, QX_SSID, QX_DEMO, DATABASE_URL, LOG_LEVEL, MIN_SCORE, MIN_PAYOUT, COOLDOWN_SEC, MAX_SIGNALS_PER_SCAN, MAX_SIGNAL_DELAY_SEC, MAX_DAILY_LOSSES, SCAN_CONCURRENCY, SIGNAL_HEADER, TZ_OFFSET_MIN, ADX_MIN, DUEL_ENABLED, ENGINE_V2, V2_MIN_SCORE, V2_MIN_GAP, INDICATOR_LAB, PA_SHADOW, PA_MIN_SCORE, TICKFEED, TREND_ENABLED, TREND_ER_MIN, TREND_HEADER, TZ_LABEL, MAX_SCAN_ASSETS, RENDER_API_KEY, RENDER_SERVICE_ID, PORT, RENDER_EXTERNAL_URL.

## 4. Market data source and limits
- Source: Quotex via unofficial library `git+https://github.com/A11ksa/API-Quotex.git` (AsyncQuotexClient), authenticated by a browser session token (QX_SSID). Read-only by design (never places orders). Demo by default (QX_DEMO=1).
- Limits/risks: unofficial and unpinned (no commit hash), can break or be blocked without notice; session token expires (needs manual /token refresh); candle-history requests are slow (~10 s per asset, timeouts) so a live tick->1M candle layer was added; OTC prices are broker-generated synthetic prices, not real market data, so price-action backtests on them are not evidence of real-market edge; no volume in feed; Quotex terms of service/regulatory status for automated access should be reviewed by the owner; history depth limited; weekend/OTC availability varies by asset.
- Mitigation plan: wrap in `DataProvider` interface, pin library to a commit, add stale-data guard (already partly present), keep only closed candles (already present).

## 5. Telegram integration
Long polling (`run_polling(drop_pending_updates=True)`), python-telegram-bot 21.6, admin IDs from env, subscribers in `users` table, signals sent with send_message / send_photo (chart card). run.py already silences httpx logging so the token is not logged in URLs - keep that. `.env.example` holds no real values (good); keep it that way.

## 6. Render deployment
- Live service `OTC-SIGNALS` (srv-dc8549vavr4c73bjlgv0): Docker web service, free plan, Singapore, branch `main`, autoDeploy on commit, health check path empty, URL otc-signals.onrender.com.
- `render.yaml`: service `otc-signals`, docker, plan free; secrets declared `sync: false` (TELEGRAM_BOT_TOKEN, ADMIN_CHAT_IDS, QX_SSID, DATABASE_URL); QX_DEMO=1, MIN_SCORE=5, MIN_PAYOUT=80.
- Risks: free plan sleeps (keep-alive thread is a workaround, unreliable); a push to `main` redeploys production instantly - hence all migration work stays on `migration/price-action` until approved; requirements include `playwright`, `cloudscraper`, `beautifulsoup4`, `loguru`, `pydantic` which may be unused (verify) and bloat the image; git is installed in the image only to fetch the Quotex library.
- Other Render services in the account (`nexus-app`, `honesty-ai-vip-bot`) are unrelated and must not be touched.

## 7. Dependencies
python-telegram-bot==21.6, asyncpg, pandas, Pillow, numpy, loguru, requests, websockets<14, setuptools<81, pydantic, playwright, cloudscraper, beautifulsoup4, API-Quotex (git). Candidates to drop after verification: playwright, cloudscraper, beautifulsoup4, loguru, pydantic. pandas/numpy are fine for raw OHLC handling (no indicator use).

## 8. Reuse vs replace
Reuse: market.py, tickfeed.py, ticks.py, store.py (additive migrations), config.py, telegram_app.py, formatter/card/chart, diag.py, health server, tracker logic in engine.py, Dockerfile/render.yaml skeleton.
Replace/remove: indicators.py, analysis.py, strategy.py, duel.py, lab.py, trend_engine.py (+ tuning/results/view patches), indicator env vars (ADX_MIN, DUEL_ENABLED, ENGINE_V2, V2_*, INDICATOR_LAB, TREND_ER_MIN), indicator tests, duplicate pa_engine.py.

## 9. Migration risks
1. Production auto-deploys from main (mitigated: branch work only).
2. Existing DB `signals` rows are indicator-era history: do not drop/alter destructively; add columns/tables via new migration versions only; get approval before any data change.
3. Monkey-patching in run.py makes behaviour hard to reason about; removing modules out of order will crash startup (engine.py imports strategy/analysis/lab).
4. OTC synthetic data: PA rules may show no real edge; require out-of-sample backtest + shadow results before live signals.
5. Unofficial Quotex API/SSID expiry.
6. SQLite fallback is ephemeral on Render free.
7. Free-plan sleep causes missed scans.
8. Existing shadow-mode PA code was never validated live (verify results in `signals`/lab tables).
9. Secrets: SSID and bot token are live credentials; rotate if ever exposed.
10. Win-rate claims: no engine can guarantee profit; score is not a probability (keep wording).

## 10. Implementation plan for Parts 2-5
**Part 2 - Core PA package (branch only).** Create `pabot/` (or `otcbot/pa/`): `models.py` (Candle, Signal), `swings.py` (fractal swings, raw OHLC), `levels.py` (support/resistance zones from swing clusters), `engines/trend_momentum.py` (HH/HL-LH/LL structure + displacement candles + body/range ratio), `engines/breakout.py` (closed-candle break of level + retest/hold), `engines/reversal.py` (rejection wicks, engulfing, structure shift at level), `engines/time_movement.py` (candle-count/time-in-range, session timing, momentum burst vs stall), `master.py` (agreement rules, conflict veto, NO TRADE default). Seed from `price_action.py`; merge `pa_engine.py` ideas; unit tests with synthetic candle fixtures; a test that scans the package to forbid indicator names.
**Part 3 - Integration.** Provider interface around market/tickfeed; rewrite `engine.py` scan loop to call Master; keep tracker; additive DB migration (engine votes, reasons, master score) with approval; remove indicator modules and env vars; update Telegram message text to show engine breakdown; PA backtest + shadow report command.
**Part 4 - Validation.** Walk-forward backtest on stored candles, shadow-mode period (e.g. 1-2 weeks) with per-engine and master accuracy, minimum-sample gates, daily-loss and cooldown safeguards; tune only on train split.
**Part 5 - Deploy.** Clean requirements/Dockerfile, update render.yaml and env docs, add health check path /health, PR migration/price-action -> main after your approval, deploy to the EXISTING Render service (no new service), rollback = redeploy `backup/pre-price-action-migration`.

## 11. Needs your decision/permission before Part 2
- Approve working on `migration/price-action` (created).
- Confirm whether DATABASE_URL points to a persistent Postgres and whether historical signals must be kept.
- Confirm continuing with the unofficial Quotex source, or supply an alternative OHLC provider.
- Allow me to read live Render env var NAMES/logs (never values) if you want the live config verified.
