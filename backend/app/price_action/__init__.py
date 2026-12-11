"""Raw price-action analysis (OHLC only). No indicator of any kind is used anywhere in this package."""
from .analyzer import AnalysisConfig, AnalysisResult, analyze
from .candle import Candle, parse_candles

__all__ = ["analyze", "AnalysisConfig", "AnalysisResult", "Candle", "parse_candles"]
