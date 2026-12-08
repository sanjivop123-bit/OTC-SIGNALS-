"""Candlestick chart image (dark theme, like the reference bot) drawn with Pillow."""
import datetime as dt
import io
from PIL import Image, ImageDraw, ImageFont
from . import config


def _font(size):
    for n in ("DejaVuSans.ttf",):
        try:
            return ImageFont.truetype(n, size)
        except Exception:
            pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _fmt(v):
    a = abs(v)
    return f"{v:.5f}" if a < 10 else (f"{v:.4f}" if a < 100 else (f"{v:.3f}" if a < 1000 else f"{v:.2f}"))


def make_chart(rows, title: str, direction: str) -> bytes:
    rows = rows[-70:]
    W, H = 1000, 560
    img = Image.new("RGB", (W, H), (6, 8, 22))
    d = ImageDraw.Draw(img)
    L, T, R, B = 20, 50, 880, 505
    hi, lo = max(r["h"] for r in rows), min(r["l"] for r in rows)
    pad = (hi - lo) * 0.08 or hi * 0.0005
    hi, lo = hi + pad, lo - pad

    def y(v):
        return T + (hi - v) / (hi - lo) * (B - T)

    fs, ft = _font(15), _font(21)
    d.text((L, 18), title, font=ft, fill=(235, 238, 250))
    for i in range(9):
        v = lo + (hi - lo) * i / 8
        yy = y(v)
        d.line([(L, yy), (R, yy)], fill=(24, 28, 48), width=1)
        d.text((R + 10, yy), _fmt(v), font=fs, fill=(150, 158, 185), anchor="lm")
    n = len(rows)
    step = (R - L) / n
    bw = max(2, step * 0.62)
    for k, r in enumerate(rows):
        cx = L + step * (k + 0.5)
        col = (38, 166, 91) if r["c"] >= r["o"] else (226, 75, 71)
        d.line([(cx, y(r["h"])), (cx, y(r["l"]))], fill=col, width=1)
        y1, y2 = sorted((y(r["o"]), y(r["c"])))
        if y2 - y1 < 1.5:
            y2 = y1 + 1.5
        d.rectangle([cx - bw / 2, y1, cx + bw / 2, y2], fill=col)
        if k % 10 == 0:
            ts = dt.datetime.utcfromtimestamp(r["t"] + config.TZ_OFFSET_MIN * 60).strftime("%H:%M")
            d.text((cx, B + 18), ts, font=fs, fill=(150, 158, 185), anchor="mm")
    last = rows[-1]
    cx = L + step * (n - 0.5)
    if direction == "CALL":
        ty = y(last["l"]) + 16
        pts, colm = [(cx, ty - 12), (cx - 9, ty + 6), (cx + 9, ty + 6)], (34, 197, 94)
    else:
        ty = y(last["h"]) - 16
        pts, colm = [(cx, ty + 12), (cx - 9, ty - 6), (cx + 9, ty - 6)], (239, 68, 68)
    d.polygon(pts, fill=colm)
    d.text((L, H - 22), config.HEADER.title(), font=fs, fill=(90, 98, 125), anchor="lm")
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()
