"""Runs every price-action module over a candle series and returns raw structure observations.
It does NOT produce trade signals (that is Part 3); it only describes what price is doing."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass, field

from .candle import Candle, candle_structure, check_series, completed_only
from .classify import StructureClassification, SidewaysResult, classify_structure, detect_sideways
from .displacement import Displacement, detect_displacement, reference_body
from .liquidity import LiquiditySweep, detect_liquidity_sweeps
from .retest import Retest, detect_retests
from .strength import CandleStrength, MovementProfile, candle_strength, movement_speed
from .structure import LabeledSwing, StructureBreak, detect_structure_breaks, label_swings
from .swings import Swing, find_swings
from .zones import Zone, find_zones, price_span


@dataclass(frozen=True)
class AnalysisConfig:
    swing_left: int = 2
    swing_right: int = 2
    zone_tol_frac: float = 0.02      # zone width as a share of the window's high-low span
    min_zone_touches: int = 2
    retest_tol_frac: float = 0.01
    retest_max_bars: int = 10
    displacement_lookback: int = 20
    displacement_body_ratio: float = 0.6
    displacement_size_mult: float = 1.8
    sideways_window: int = 30
    sideways_drift_frac: float = 0.3
    speed_window: int = 5
    min_candles: int = 30


@dataclass
class AnalysisResult:
    candles_analysed: int
    series_issues: list[str]
    last_candle: dict | None
    last_candle_strength: CandleStrength | None
    movement: MovementProfile | None
    swings: list[Swing] = field(default_factory=list)
    labeled_swings: list[LabeledSwing] = field(default_factory=list)
    breaks: list[StructureBreak] = field(default_factory=list)
    zones: list[Zone] = field(default_factory=list)
    sweeps: list[LiquiditySweep] = field(default_factory=list)
    displacements: list[Displacement] = field(default_factory=list)
    retests: list[Retest] = field(default_factory=list)
    sideways: SidewaysResult | None = None
    classification: StructureClassification | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def analyze(candles: Sequence[Candle], *, now: float | None = None, interval_sec: int = 60,
            config: AnalysisConfig | None = None) -> AnalysisResult:
    cfg = config or AnalysisConfig()
    cs = completed_only(candles, now, interval_sec)
    issues = check_series(cs, interval_sec)
    if not cs:
        res = AnalysisResult(0, issues, None, None, None)
        res.classification = StructureClassification("insufficient_data", "unknown", None, ["no completed candles"])
        return res

    swings = find_swings(cs, cfg.swing_left, cfg.swing_right)
    span = price_span(cs[-max(cfg.sideways_window, cfg.min_candles) * 2:])
    labeled = label_swings(swings)
    breaks = detect_structure_breaks(cs, swings)
    zones = find_zones(swings, cfg.zone_tol_frac * span, cfg.min_zone_touches)
    sweeps = detect_liquidity_sweeps(cs, swings)
    disp = detect_displacement(cs, cfg.displacement_lookback, cfg.displacement_body_ratio, cfg.displacement_size_mult)
    retests = detect_retests(cs, breaks, cfg.retest_tol_frac * span, cfg.retest_max_bars)
    sideways = detect_sideways(cs, labeled, breaks, cfg.sideways_window, cfg.sideways_drift_frac)
    classification = classify_structure(cs, labeled, breaks, sideways, cfg.min_candles)

    last = cs[-1]
    cstruct = candle_structure(last)
    ref = reference_body(cs[-cfg.displacement_lookback - 1:-1] or cs)
    return AnalysisResult(
        candles_analysed=len(cs), series_issues=issues,
        last_candle={"ts": last.ts, "direction": cstruct.direction, "shape": cstruct.shape,
                     "body_ratio": cstruct.metrics.body_ratio, "upper_ratio": cstruct.metrics.upper_ratio,
                     "lower_ratio": cstruct.metrics.lower_ratio, "close_position": cstruct.metrics.close_position},
        last_candle_strength=candle_strength(last, ref),
        movement=movement_speed(cs, cfg.speed_window),
        swings=swings, labeled_swings=labeled, breaks=breaks, zones=zones, sweeps=sweeps,
        displacements=disp, retests=retests, sideways=sideways, classification=classification)
