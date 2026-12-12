"""Outcome classification, win rate, payout-adjusted returns, drawdown. Pure functions."""
from math import sqrt
from typing import Any, Dict, Iterable, List, Optional, Sequence

WIN, LOSS, DRAW, CANCELLED, UNVERIFIED = "WIN", "LOSS", "DRAW", "CANCELLED", "UNVERIFIED"
DEFAULT_PAYOUTS = (0.80, 0.85, 0.90)   # ASSUMPTION scenarios only; real payout is used when the dataset supplies it
MIN_SAMPLE = 100


def classify(direction: str, entry: float, expiry: float, eps: float = 1e-9) -> str:
    if abs(expiry - entry) <= eps * abs(entry):
        return DRAW
    up = expiry > entry
    return WIN if (up and direction == "CALL") or (not up and direction == "PUT") else LOSS


def win_rate(wins: int, losses: int) -> Optional[float]:
    """Wins / (Wins + Losses) * 100. Draws, cancelled and unverified are excluded."""
    n = wins + losses
    return None if n == 0 else 100.0 * wins / n


def breakeven_win_rate(payout: float) -> float:
    """Win rate (%) at which net return is zero for a win paying `payout` per 1 staked, loss = -1."""
    if payout <= 0:
        raise ValueError("payout must be > 0")
    return 100.0 / (1.0 + payout)


def trade_pnl(status: str, stake: float, payout: Optional[float], draw_refund: bool = True) -> float:
    if status == WIN:
        if payout is None:
            raise ValueError("payout required for a win")
        return stake * payout
    if status == LOSS:
        return -stake
    if status == DRAW:
        return 0.0 if draw_refund else -stake
    return 0.0


def wilson_interval(wins: int, n: int, z: float = 1.96) -> Optional[List[float]]:
    if n == 0:
        return None
    p = wins / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [100 * (c - h), 100 * (c + h)]


def max_drawdown(pnls: Sequence[float]) -> float:
    """Largest peak-to-trough fall of the cumulative P&L curve (>= 0, in stake units)."""
    peak = cum = worst = 0.0
    for p in pnls:
        cum += p
        peak = max(peak, cum)
        worst = max(worst, peak - cum)
    return worst


def _core(trades: Sequence[Any], payouts: Iterable[float], stake: float, draw_refund: bool) -> Dict[str, Any]:
    c = {s: 0 for s in (WIN, LOSS, DRAW, CANCELLED, UNVERIFIED)}
    for t in trades:
        c[t.status] += 1
    w, l, d = c[WIN], c[LOSS], c[DRAW]
    ordered = sorted((t for t in trades if t.status in (WIN, LOSS, DRAW)), key=lambda t: t.entry_time)
    out: Dict[str, Any] = {
        "signals": len(trades), "wins": w, "losses": l, "draws": d,
        "cancelled": c[CANCELLED], "unverified": c[UNVERIFIED], "verified_trades": w + l + d,
        "win_rate_pct": win_rate(w, l), "wilson95_pct": wilson_interval(w, w + l),
        "sample_warning": None if w + l >= MIN_SAMPLE else
        f"only {w + l} decided trades (< {MIN_SAMPLE}): result is statistically unreliable",
        "scenarios": {},
    }
    for p in payouts:
        pnls = [trade_pnl(t.status, stake, p, draw_refund) for t in ordered]
        net = sum(pnls)
        out["scenarios"][f"{p:.2f}"] = {
            "assumed_payout": p, "breakeven_win_rate_pct": breakeven_win_rate(p),
            "net_return": net, "roi_pct_of_staked": (100 * net / (stake * len(ordered))) if ordered else None,
            "max_drawdown": max_drawdown(pnls)}
    known = [t for t in ordered if getattr(t, "payout", None) is not None]
    if ordered and len(known) == len(ordered):
        pnls = [trade_pnl(t.status, stake, t.payout, draw_refund) for t in ordered]
        out["actual_payout"] = {"net_return": sum(pnls), "max_drawdown": max_drawdown(pnls)}
    else:
        out["actual_payout"] = None   # unknown payout is never guessed
    return out


def summarize(trades: Sequence[Any], payouts: Iterable[float] = DEFAULT_PAYOUTS, stake: float = 1.0,
              draw_refund: bool = True) -> Dict[str, Any]:
    payouts = tuple(payouts)
    res = _core(trades, payouts, stake, draw_refund)
    for name, key in (("by_asset", lambda t: t.asset), ("by_session", lambda t: t.session),
                      ("by_condition", lambda t: t.condition)):
        groups: Dict[str, List[Any]] = {}
        for t in trades:
            groups.setdefault(key(t), []).append(t)
        res[name] = {k: _core(v, payouts, stake, draw_refund) for k, v in sorted(groups.items())}
    return res
