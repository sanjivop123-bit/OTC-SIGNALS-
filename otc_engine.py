"""OTCharts adapter and deterministic multi-indicator OTC signal engine."""
import os
from datetime import datetime, timezone

DEFAULT_PAIRS=["EURUSD_otc","GBPUSD_otc","USDJPY_otc","AUDUSD_otc","NZDUSD_otc"]
class OTCSignalEngine:
    def __init__(self):
        try:
            from otcharts import Client
        except ImportError as e:
            raise RuntimeError("Install OTCharts SDK: pip install otcharts") from e
        if not os.getenv("OTCHARTS_API_KEY"):
            raise RuntimeError("OTCHARTS_API_KEY is not configured")
        self.client=Client()

    def symbols(self):
        return list(self.client.symbols("quotex"))

    def candles(self,symbol,tf=60,limit=120):
        return list(self.client.candles("quotex",symbol,tf=tf,limit=limit))

    @staticmethod
    def _ema(values,period):
        k=2/(period+1); out=[]; e=values[0]
        for x in values: e=x*k+e*(1-k); out.append(e)
        return out

    @staticmethod
    def _rsi(values,n=14):
        diffs=[b-a for a,b in zip(values,values[1:])]
        if len(diffs)<n:return 50
        gains=[max(x,0) for x in diffs[-n:]]
        losses=[max(-x,0) for x in diffs[-n:]]
        ag=sum(gains)/n; al=sum(losses)/n
        if al==0:return 100 if ag else 50
        return 100-100/(1+ag/al)

    def analyse(self,symbol):
        bars=self.candles(symbol,tf=60,limit=100)
        # Ignore newest candle because it may still be forming.
        bars=bars[:-1]
        if len(bars)<40:return None
        def val(bar,name,alt=None):
            x=getattr(bar,name,None)
            if x is None and alt: x=getattr(bar,alt,None)
            return float(x)
        closes=[val(b,"close","c") for b in bars]
        highs=[val(b,"high","h") for b in bars]
        lows=[val(b,"low","l") for b in bars]
        e9=self._ema(closes,9)[-1]; e21=self._ema(closes,21)[-1]
        rsi=self._rsi(closes)
        score=0; reasons=[]
        if e9>e21: score+=1; reasons.append("EMA 9 above EMA 21")
        else: score-=1; reasons.append("EMA 9 below EMA 21")
        if closes[-1]>e21: score+=1; reasons.append("price above EMA 21")
        else: score-=1; reasons.append("price below EMA 21")
        if rsi>=55: score+=1; reasons.append(f"RSI bullish ({rsi:.0f})")
        elif rsi<=45: score-=1; reasons.append(f"RSI bearish ({rsi:.0f})")
        last_hi=highs[-3:]; last_lo=lows[-3:]
        if all(b>a for a,b in zip(last_hi,last_hi[1:])) and all(b>a for a,b in zip(last_lo,last_lo[1:])):
            score+=1; reasons.append("higher highs and higher lows")
        elif all(b<a for a,b in zip(last_hi,last_hi[1:])) and all(b<a for a,b in zip(last_lo,last_lo[1:])):
            score-=1; reasons.append("lower highs and lower lows")
        # Candle body momentum confirmation.
        body=closes[-1]-val(bars[-1],"open","o")
        if body>0: score+=1; reasons.append("last closed candle bullish")
        elif body<0: score-=1; reasons.append("last closed candle bearish")
        if abs(score)<3:return None
        direction="CALL" if score>0 else "PUT"
        candle_time=getattr(bars[-1],"time",None)
        if hasattr(candle_time,"isoformat"): candle_time=candle_time.isoformat()
        return {"direction":direction,"score":score,"score_abs":abs(score),
                "analysis":", ".join(reasons[:4]),"candle_time":str(candle_time)}
