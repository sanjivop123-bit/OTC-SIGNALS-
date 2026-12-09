"""Candlestick chart image (dark theme, like the reference bot) drawn with Pillow.
Header: 'NAME 1M IST' on the left, CALL/PUT on the right; dashed last-price line with a price tag."""
import datetime as dt
import io
from PIL import Image, ImageDraw, ImageFont
from . import config


def _font(size, bold=False):
    names = ("DejaVuSansMono-Bold.ttf", "DejaVuSans-Bold.ttf") if bold else ("DejaVuSansMono.ttf", "DejaVuSans.ttf")
    for n in names:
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
    img = Image.new("RGB", (W, H), (8, 10, 22))
    d = ImageDraw.Draw(img)
    L, T, R, B = 20, 62, 880, 505
    hi, lo = max(r["h"] for r in rows), min(r["l"] for r in rows)
    pad = (hi - lo) * 0.08 or hi * 0.0005
    hi, lo = hi + pad, lo - pad

    def y(v):
        return T + (hi - v) / (hi - lo) * (B - T)

    fs, ft = _font(15), _font(21)
    up = direction == "CALL"
    accent = (34, 197, 94) if up else (239, 68, 68)
    d.rectangle([0, 0, W, 44], fill=(16, 20, 36))
    d.text((L, 22), title, font=ft, fill=(225, 230, 245), anchor="lm")
    d.text((W - 24, 22), "CALL" if up else "PUT", font=_font(22, True), fill=accent, anchor="rm")
    for i in range(9):
        v = lo + (hi - lo) * i / 8
        yy = y(v)
        d.line([(L, yy), (R, yy)], fill=(22, 26, 44), width=1)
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
    ly = y(last["c"])
    tag = (38, 166, 91) if last["c"] >= last["o"] else (226, 75, 71)
    x = L
    while x < R:
        d.line([(x, ly), (min(x + 6, R), ly)], fill=tag, width=1)
        x += 11
    d.rectangle([R + 2, ly - 11, W - 6, ly + 11], fill=tag)
    d.text((R + 8, ly), _fmt(last["c"]), font=fs, fill=(255, 255, 255), anchor="lm")
    if up:
        ty = y(last["l"]) + 16
        pts = [(cx, ty - 12), (cx - 9, ty + 6), (cx + 9, ty + 6)]
    else:
        ty = y(last["h"]) - 16
        pts = [(cx, ty + 12), (cx - 9, ty - 6), (cx + 9, ty - 6)]
    d.polygon(pts, fill=accent)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()
