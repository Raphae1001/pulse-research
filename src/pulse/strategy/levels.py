"""Support/resistance levels from confirmed swing highs/lows, and the
breakout/rebound candidates they produce (the ones the 3 strategies and the
hypotheses do not already cover). A reasonable first pass, like every other
strategy in this codebase -- the thresholds below are not tuned, and
nothing here claims an edge; this only emits ML *candidates* for
`pulse.ml.labels` to score, same contract as `signals.CandidateSignal`.

Point-in-time discipline: a swing high/low at bar `i` is only usable
from bar `i + PIVOT_LOOKAHEAD` onward -- it takes that many further
bars with no higher high (lower low) between them for the pivot to be
*confirmed*. `swing_levels` returns each level already shifted to the
bar where it first becomes knowable, never the bar it occurred on.
"""

import pandas as pd

from pulse.strategy import indicators
from pulse.strategy.costs import Direction
from pulse.strategy.signals import CandidateSignal

PIVOT_LOOKBACK = 5
PIVOT_LOOKAHEAD = 5
ATR_PERIOD = 14
# A close beyond the level by this many ATR counts as a breakout; a bar
# that touches within this many ATR of a level and reverses away from
# it (without closing through) counts as a rebound.
LEVEL_PROXIMITY_ATR = 0.3
BREAKOUT_CONFIRM_ATR = 0.2
# Only the MOST RECENT levels on each side stay "active": a level from
# years ago, long since left behind, is neither a realistic trading
# reference nor (with potentially tens of thousands of pivots over a
# multi-year M5 history) something worth checking every bar against --
# this bounds the per-bar cost as well as matching how a level actually
# gets used in practice.
MAX_ACTIVE_LEVELS_PER_SIDE = 20


def swing_levels(high: pd.Series, low: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Confirmed swing-high (resistance) / swing-low (support) prices,
    indexed like `high`/`low` but each value only appearing from
    `PIVOT_LOOKAHEAD` bars after the pivot bar itself -- see module
    docstring. NaN where no pivot has just been confirmed at that bar.
    """
    window = PIVOT_LOOKBACK + PIVOT_LOOKAHEAD + 1
    is_pivot_high = high == high.rolling(window, center=True, min_periods=window).max()
    is_pivot_low = low == low.rolling(window, center=True, min_periods=window).min()

    pivot_high_price = high.where(is_pivot_high)
    pivot_low_price = low.where(is_pivot_low)

    # The rolling-center window already looks PIVOT_LOOKAHEAD bars
    # ahead to decide bar i is a pivot; shifting by PIVOT_LOOKAHEAD
    # moves that knowledge to the bar where it actually becomes
    # available (i + PIVOT_LOOKAHEAD), not the pivot's own bar.
    resistance = pivot_high_price.shift(PIVOT_LOOKAHEAD)
    support = pivot_low_price.shift(PIVOT_LOOKAHEAD)
    return resistance, support


def generate_level_breakout_rebound_signals(
    trigger: pd.DataFrame, filter_: pd.DataFrame | None = None, *, atr_period: int = ATR_PERIOD
) -> list[CandidateSignal]:
    """One candidate per bar where price either closes through a
    confirmed swing level by at least `BREAKOUT_CONFIRM_ATR` (breakout,
    traded in the breakout's own direction) or touches within
    `LEVEL_PROXIMITY_ATR` of one and closes back away from it without
    breaking through (rebound, traded against the level -- a fade).
    `filter_` is accepted for interface symmetry with the 3 core
    strategies; not used here.
    """
    del filter_
    atr = indicators.atr(trigger["high"], trigger["low"], trigger["close"], atr_period)
    resistance, support = swing_levels(trigger["high"], trigger["low"])
    resistance_values = resistance.to_numpy()
    support_values = support.to_numpy()

    signals: list[CandidateSignal] = []
    active_res: list[float] = []
    active_sup: list[float] = []
    n = len(trigger)
    for i in range(n):
        # Newly-confirmed levels as of this bar join the running set
        # once, here -- an O(n) forward pass over the whole frame
        # instead of re-scanning everything seen so far at every bar.
        if not pd.isna(resistance_values[i]):
            active_res.append(float(resistance_values[i]))
            if len(active_res) > MAX_ACTIVE_LEVELS_PER_SIDE:
                active_res.pop(0)
        if not pd.isna(support_values[i]):
            active_sup.append(float(support_values[i]))
            if len(active_sup) > MAX_ACTIVE_LEVELS_PER_SIDE:
                active_sup.pop(0)

        stop = atr.iloc[i]
        if pd.isna(stop) or stop <= 0:
            continue
        close = float(trigger["close"].iloc[i])
        high = float(trigger["high"].iloc[i])
        low = float(trigger["low"].iloc[i])
        ts = trigger.index[i]

        for level in active_res:
            distance_atr = (close - level) / stop
            if distance_atr >= BREAKOUT_CONFIRM_ATR:
                signals.append(_breakout_signal(ts, close, stop, "long", level, "resistance"))
                break
            if high >= level - LEVEL_PROXIMITY_ATR * stop and close < level:
                signals.append(_rebound_signal(ts, close, stop, "short", level, "resistance"))
                break

        for level in active_sup:
            distance_atr = (level - close) / stop
            if distance_atr >= BREAKOUT_CONFIRM_ATR:
                signals.append(_breakout_signal(ts, close, stop, "short", level, "support"))
                break
            if low <= level + LEVEL_PROXIMITY_ATR * stop and close > level:
                signals.append(_rebound_signal(ts, close, stop, "long", level, "support"))
                break

    return signals


def _breakout_signal(
    ts: pd.Timestamp, close: float, stop: float, direction: Direction, level: float, kind: str
) -> CandidateSignal:
    return CandidateSignal(
        ts=ts, strategy="hyp_level_breakout", direction=direction, entry_price=close,
        stop_distance=float(stop),
        reason=f"hyp_level_breakout: close {close:.3f} cleared {kind} level {level:.3f}",
    )


def _rebound_signal(
    ts: pd.Timestamp, close: float, stop: float, direction: Direction, level: float, kind: str
) -> CandidateSignal:
    return CandidateSignal(
        ts=ts, strategy="hyp_level_rebound", direction=direction, entry_price=close,
        stop_distance=float(stop),
        reason=(
            f"hyp_level_rebound: price rejected {kind} level {level:.3f}, "
            f"closed back at {close:.3f}"
        ),
    )
