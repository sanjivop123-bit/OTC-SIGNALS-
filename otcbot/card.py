"""Signal picture: asset badges + direction arrow, drawn with Pillow (no downloads, no copyrighted logos)."""
import hashlib
import io
from PIL import Image, ImageDraw, ImageFont


def _font(size):
    for n in ("DejaVuSans-Bold.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(n, size)
        except Exception:
            pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _col(t):
    h = int(hashlib.md5(t.encode()).hexdigest()[:6], 16)
    return ((h >> 16) % 130 + 70, (h >> 8) % 130 + 70, h % 130 + 70)


def make(asset: str, direction: str) -> bytes:
    base = asset.replace("_otc", "").replace("_OTC", "").upper()
    pair = len(base) == 6 and base.isalpha()
    a, b = (base[:3], base[3:]) if pair else (base[:4], "")
    up = direction == "CALL"
    accent = (34, 197, 94) if up else (239, 68, 68)
    W, H = 800, 420
    img = Image.new("RGB", (W, H), (18, 22, 38))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 12], fill=accent)
    for cx, t in ((190, a), (300, b)) if b else ((245, a),):
        d.ellipse([cx - 70, 100, cx + 70, 240], fill=_col(t), outline=(255, 255, 255), width=4)
        d.text((cx, 170), t, font=_font(44), fill=(255, 255, 255), anchor="mm")
    cx = 620
    if up:
        d.polygon([(cx, 90), (cx - 85, 190), (cx - 32, 190), (cx - 32, 250), (cx + 32, 250), (cx + 32, 190), (cx + 85, 190)], fill=accent)
    else:
        d.polygon([(cx, 250), (cx - 85, 150), (cx - 32, 150), (cx - 32, 90), (cx + 32, 90), (cx + 32, 150), (cx + 85, 150)], fill=accent)
    d.text((cx, 295), "CALL" if up else "PUT", font=_font(52), fill=accent, anchor="mm")
    title = (f"{a}/{b} OTC" if b else f"{a} OTC")
    d.text((W // 2 - 90, 340), title, font=_font(54), fill=(255, 255, 255), anchor="mm")
    d.text((W // 2 - 90, 392), "1 Minute chart  |  Expiry 2 Minutes", font=_font(26), fill=(160, 170, 190), anchor="mm")
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()
