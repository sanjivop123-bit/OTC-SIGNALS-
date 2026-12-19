"""AI engine: an LLM reads the raw candles on its own and must agree before a signal is sent.
Enabled only when GEMINI_API_KEY is set. If it is set and the call fails, the signal is NOT sent.
A failed call is retried once (timeout / 5xx) before giving up; 429 (quota) is not retried so
no extra quota is burned. The agree rule is unchanged."""
import asyncio
import json
import logging
import os
import time

import requests

log = logging.getLogger("ai_engine")

last_info = {}      # raw answer of the latest AI call (read by the learning engine)
ATTEMPTS = 2        # 1 call + 1 retry (a retry only happens after a failure)
PER_TRY_TIMEOUT = 10 # seconds per HTTP attempt
OVERALL_TIMEOUT = 22  # hard cap for the whole AI check

PROMPT = (
    "You are a strict price-action analyst for short-expiry trading. Use only the raw OHLC candles below. "
    "Predict the direction of price over the 2 minutes that start one minute after the last candle closes. "
    "Check in order: (1) 5 minute swing structure, (2) 2 minute momentum and candle bodies, "
    "(3) nearby support/resistance that could block the move, (4) rejection wicks or exhaustion after a long run, "
    "(5) choppy or sideways price. If any check argues against the move, answer WAIT. "
    "Our price-action engines found the candidate signal given at the end (trend with momentum, or trend reversal). "
    "You decide whether it is sent. Study the wicks and bodies of the last two candles (long lower wicks = buyers defending, long upper wicks = sellers), decide whether this is continuation or a real reversal, compare the last candle's high and low with the previous candle's, judge who dominates, buyers or sellers, and whether the momentum could fail and fall back the other way; whether price will keep trending or "
    "reject at a level and fall or rise the other way; look at both CALL and PUT sides. "
    "Answer the candidate's direction only if it is clearly the best side, otherwise WAIT. "
    "Reply with JSON only: {\"direction\": \"CALL\" | \"PUT\" | \"WAIT\", \"confidence\": 0-100}\n"
)


def enabled() -> bool:
    return bool(os.getenv("GEMINI_API_KEY", "").strip())


def _table(rows):
    return "\n".join("%s,%s,%s,%s" % (r["o"], r["h"], r["l"], r["c"]) for r in rows)


def _ask(c1, c5, ctx="") -> str:
    model = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
    text = PROMPT + "\n5 minute candles (open,high,low,close; oldest first):\n" + _table(c5[-30:]) + \
        "\n\n2 minute candles:\n" + _table(c1[-60:]) + "\n\nCandidate signal: " + ctx
    url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % model
    headers = {"x-goog-api-key": os.environ["GEMINI_API_KEY"].strip()}
    body = {"contents": [{"parts": [{"text": text}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}
    for attempt in range(ATTEMPTS):
        last = attempt + 1 >= ATTEMPTS
        try:
            r = requests.post(url, headers=headers, json=body, timeout=PER_TRY_TIMEOUT)
        except (requests.Timeout, requests.ConnectionError):
            if last:
                raise
            time.sleep(1.0)
            continue
        if r.status_code in (500, 502, 503, 504) and not last:
            time.sleep(1.0)
            continue
        r.raise_for_status()
        out = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        ans = json.loads(out)
        last_info.update(dir=str(ans.get("direction", "WAIT")).upper(), conf=float(ans.get("confidence", 0)))
        if float(ans.get("confidence", 0)) < float(os.getenv("AI_MIN_CONFIDENCE", "65")):
            return "WAIT"
        return str(ans.get("direction", "WAIT")).upper()
    raise RuntimeError("AI engine: no attempt made")


async def agrees(direction, c1, c5, ctx="") -> bool:
    if not enabled():
        return True
    last_info.clear()
    t0 = time.time()
    try:
        got = await asyncio.wait_for(asyncio.to_thread(_ask, c1, c5, ctx), OVERALL_TIMEOUT)
    except Exception as ex:  # noqa
        code = getattr(getattr(ex, "response", None), "status_code", "")
        log.warning("AI engine failed (%s %s): signal not sent", type(ex).__name__, code)
        return False
    last_info["secs"] = round(time.time() - t0, 1)
    log.info("AI engine: %s (price action engines: %s)", got, direction)
    return got == direction
