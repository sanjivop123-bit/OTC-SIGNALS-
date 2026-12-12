"""Historical data loading with mandatory provenance. Refuses mislabelled or malformed data."""
import csv
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

from engines.common import Candle

DATA_KINDS = ("quotex_otc", "forex_spot", "other")


class DataError(ValueError):
    pass


@dataclass(frozen=True)
class DatasetMeta:
    provider: str
    data_kind: str
    asset: str
    timeframe_s: int
    start: datetime
    end: datetime
    n_candles: int
    payout: Optional[float]
    notes: Tuple[str, ...]

    def describe(self) -> dict:
        d = self.__dict__.copy()
        d["start"], d["end"] = self.start.isoformat(), self.end.isoformat()
        d["notes"] = list(self.notes)
        d["is_quotex_otc"] = self.data_kind == "quotex_otc"
        return d


@dataclass
class Dataset:
    meta: DatasetMeta
    candles: List[Candle]


def _ts(v: str) -> datetime:
    v = v.strip()
    if v.isdigit():
        return datetime.fromtimestamp(int(v), tz=timezone.utc)
    t = datetime.fromisoformat(v.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise DataError("naive timestamp in data; timestamps must carry a timezone")
    return t.astimezone(timezone.utc)


def build_dataset(candles: List[Candle], *, provider: str, data_kind: str, asset: str, timeframe_s: int = 60,
                  payout: Optional[float] = None, notes=()) -> Dataset:
    if not provider or not provider.strip():
        raise DataError("provider is required (where did this data come from?)")
    if data_kind not in DATA_KINDS:
        raise DataError(f"data_kind must be one of {DATA_KINDS}")
    if payout is not None and not (0 < payout < 1.5):
        raise DataError("payout must be a fraction such as 0.85")
    if not candles:
        raise DataError("no candles")
    for a, b in zip(candles, candles[1:]):
        if b.ts == a.ts:
            raise DataError(f"duplicate candle at {b.ts.isoformat()}")
        if b.ts < a.ts:
            raise DataError(f"candles not chronological at {b.ts.isoformat()}")
    for c in candles:
        if c.ts.tzinfo is None or int(c.ts.timestamp()) % timeframe_s:
            raise DataError("timestamp not timezone-aware or not aligned to the timeframe")
        if not (c.high >= max(c.open, c.close) and c.low <= min(c.open, c.close) and c.low > 0):
            raise DataError(f"malformed OHLC at {c.ts.isoformat()}")
    meta = DatasetMeta(provider.strip(), data_kind, asset, timeframe_s, candles[0].ts, candles[-1].ts,
                       len(candles), payout, tuple(notes))
    return Dataset(meta, list(candles))


def load_csv_dataset(csv_path: str | Path, meta_path: str | Path) -> Dataset:
    """CSV columns: open_time (epoch s or ISO with tz), open, high, low, close.
    Meta JSON: provider, data_kind, asset, [timeframe_s], [payout], [notes]."""
    meta = json.loads(Path(meta_path).read_text())
    for k in ("provider", "data_kind", "asset"):
        if not meta.get(k):
            raise DataError(f"meta file is missing '{k}'")
    with Path(csv_path).open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    candles = [Candle(_ts(r["open_time"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]))
               for r in rows]
    return build_dataset(candles, provider=meta["provider"], data_kind=meta["data_kind"], asset=meta["asset"],
                         timeframe_s=int(meta.get("timeframe_s", 60)), payout=meta.get("payout"),
                         notes=meta.get("notes", []))
