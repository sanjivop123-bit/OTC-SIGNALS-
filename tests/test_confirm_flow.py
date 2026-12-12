"""A setup is silent on its first candle; it is sent only after confirmation, 60s before entry, and never cancelled."""
import asyncio
import time

from otcbot import ai_engine, confirm, engine as eng, pa_signal


class Feed:
    connected, now = True, 0

    def tradable(self):
        return ["X_otc"]

    def payout(self, a):
        return 90

    async def candles(self, a, tf, count, max_age_candles=1):
        return [{"t": self.now - tf, "o": 1.0, "h": 1.2, "l": 0.9, "c": 1.1}]


def run_flow(monkeypatch, ok, ai=True):
    sent = []

    async def publish(self, a, d, price, scan_ts, rows=None):
        sent.append((scan_ts, d.entry_ts))

    async def agrees(*a):
        return ai

    monkeypatch.setattr(eng.Engine, "publish", publish)
    monkeypatch.setattr(ai_engine, "agrees", agrees)
    monkeypatch.setattr(confirm, "confirmed", lambda *a: ok)
    monkeypatch.setattr(pa_signal, "best_htf", lambda c1, c5: c5)
    monkeypatch.setattr(pa_signal, "analyse", lambda m, a, c1, c5, p: pa_signal.Decision(
        direction="CALL", score=80, candle_t=c1[-1]["t"]))
    feed = Feed()
    e = eng.Engine(feed, None, None, None, None)
    first = int(time.time() // 60) * 60

    async def go():
        feed.now = first
        await e.scan(first)
        assert sent == []                      # nothing before confirmation
        feed.now = first + 60
        await e.scan(first + 60)

    asyncio.run(go())
    return sent, first


def test_sent_only_after_confirmation(monkeypatch):
    sent, first = run_flow(monkeypatch, True)
    assert sent == [(first + 60, first + 120)]


def test_unconfirmed_sends_nothing(monkeypatch):
    assert run_flow(monkeypatch, False)[0] == []


def test_ai_disagrees_sends_nothing(monkeypatch):
    assert run_flow(monkeypatch, True, ai=False)[0] == []


def test_no_cancel_path():
    assert not hasattr(eng.Engine, "confirm_and_track")
