"""AI engine: an LLM reads the raw candles on its own and must agree before a signal is sent.
Enabled only when GEMINI_API_KEY is set. If it is set and the call fails, the signal is NOT sent."""
import asyncio
import json
import logging
import os

import requests

log = logging.getLogger("ai_engine")

PROMPT = (
    "You are a price-action analyst. Use only the raw OHLC candles below (no indicators). "
    "Decide the direction of price over the 2 minutes that start one minute after the last candle closes. "
    "Answer WAIT unless the evidence is clear. Reply with JSON only: {\"direction\": \"CALL\" | \"PUT\" | \"WAIT\"}\n"
)


def enabled() -> bool:
    return bool(os.getenv("GEMINI_API_KEY", "").strip())


def _table(rows):
    return "\n".join("%s,%s,%s,%s" % (r["o"], r["h"], r["l"], r["c"]) for r in rows)


def _ask(c1, c5) -> str:
    model = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
    text = PROMPT + "\n5 minute candles (open,high,low,close; oldest first):\n" + _table(c5[-20:]) + \
        "\n\n1 minute candles:\n" + _table(c1[-40:])
    r = requests.post(
        "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % model,
        headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"].strip()},
        json={"contents": [{"parts": [{"text": text}]}],
              "generationConfig": {"responseMimeType": "application/json"}},
        timeout=10)
    r.raise_for_status()
    out = r.json()["candidates"][0]["content"]["parts"][0]["text"]
    return str(json.loads(out).get("direction", "WAIT")).upper()


async def agrees(direction, c1, c5) -> bool:
    if not enabled():
        return True
    try:
        got = await asyncio.wait_for(asyncio.to_thread(_ask, c1, c5), 12)
    except Exception as ex:  # noqa
        log.warning("AI engine failed (%s): signal not sent", type(ex).__name__)
        return False
    log.info("AI engine: %s (price action engines: %s)", got, direction)
    return got == direction
