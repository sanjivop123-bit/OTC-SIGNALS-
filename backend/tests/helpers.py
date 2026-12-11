from app.price_action import Candle


def c(i, o, h, l, cl):
    return Candle(ts=i * 60, o=o, h=h, l=l, c=cl)


def build(closes, wick=0.2):
    out, prev = [], closes[0]
    for i, x in enumerate(closes):
        out.append(c(i, prev, max(prev, x) + wick, min(prev, x) - wick, x))
        prev = x
    return out


UP = [10, 11, 12, 13, 12, 11.5, 13, 14, 15, 14, 13.5, 15, 16, 17, 16, 15.5, 17, 18]
DOWN = [40 - x for x in UP]
