"""Automatically-detected chart patterns: double top/bottom, triangle,
flag, breakout + retest, range. Built on the same confirmed swing-level
infrastructure as `pulse.strategy.levels` (point-in-time discipline
inherited from there: a pivot only counts once `PIVOT_LOOKAHEAD` bars
have confirmed it). A reasonable first pass, like every heuristic in
this codebase -- the thresholds below are not tuned and detecting a
shape is not a claim that it predicts anything; that is for the model
to learn or not.
"""

import pandas as pd

from pulse.strategy import indicators
from pulse.strategy.levels import swing_levels

ATR_PERIOD = 14

# Double top/bottom: two confirmed peaks/troughs this close together
# (in ATR) count as "the same level"; the point between them must have
# retraced at least this many ATR to count as a real neckline, not
# just noise on an otherwise flat top.
DOUBLE_LEVEL_TOLERANCE_ATR = 0.5
DOUBLE_NECKLINE_MIN_DEPTH_ATR = 1.0

# Range: price has stayed within [support, resistance] for at least
# this many bars with no confirmed breakout of either.
RANGE_MIN_BARS = 20

# Flag: an impulse of at least this many ATR over FLAG_IMPULSE_BARS,
# followed by FLAG_CONSOLIDATION_BARS of a tight range (at most this
# fraction of the impulse's own size).
FLAG_IMPULSE_BARS = 12
FLAG_IMPULSE_MIN_ATR = 3.0
FLAG_CONSOLIDATION_BARS = 6
FLAG_CONSOLIDATION_MAX_FRACTION_OF_IMPULSE = 0.4

# Breakout + retest: a confirmed level closed through, then price
# returns within this many ATR of it within this many bars (on the
# correct side -- not closing back through the other way).
RETEST_MAX_BARS = 20
RETEST_PROXIMITY_ATR = 0.3


def _double_pattern(p1: float, p2: float, between: float | None, stop: float) -> bool:
    if between is None:
        return False
    return (
        abs(p1 - p2) <= DOUBLE_LEVEL_TOLERANCE_ATR * stop
        and abs(min(p1, p2) - between) >= DOUBLE_NECKLINE_MIN_DEPTH_ATR * stop
    )


def _triangle(recent_highs: list[float], recent_lows: list[float]) -> bool:
    if len(recent_highs) < 2 or len(recent_lows) < 2:
        return False
    highs_falling_or_flat = recent_highs[-1] <= recent_highs[-2]
    lows_rising_or_flat = recent_lows[-1] >= recent_lows[-2]
    converging = (recent_highs[-1] - recent_lows[-1]) < (recent_highs[-2] - recent_lows[-2])
    return highs_falling_or_flat and lows_rising_or_flat and converging


def chart_pattern_features(trigger: pd.DataFrame, *, atr_period: int = ATR_PERIOD) -> pd.DataFrame:
    """One boolean column per pattern, indexed like `trigger`. All
    patterns are computed together in one forward pass over a shared
    running list of confirmed swing levels (bounded lookback, so this
    stays linear in the number of bars)."""
    high, low, close = trigger["high"], trigger["low"], trigger["close"]
    atr = indicators.atr(high, low, close, atr_period)
    resistance, support = swing_levels(high, low)
    resistance_values = resistance.to_numpy()
    support_values = support.to_numpy()
    close_values = close.to_numpy()

    n = len(trigger)
    columns = {
        "pattern_double_top": [False] * n,
        "pattern_double_bottom": [False] * n,
        "pattern_triangle": [False] * n,
        "pattern_flag_bullish": [False] * n,
        "pattern_flag_bearish": [False] * n,
        "pattern_breakout_retest_up": [False] * n,
        "pattern_breakout_retest_down": [False] * n,
        "pattern_range": [False] * n,
    }

    confirmed_highs: list[tuple[int, float]] = []  # (bar index, price), newest last
    confirmed_lows: list[tuple[int, float]] = []

    for i in range(n):
        stop = atr.iloc[i]
        has_atr = pd.notna(stop) and stop > 0
        stop_f = float(stop) if has_atr else 0.0
        price = float(close_values[i])

        if not pd.isna(resistance_values[i]):
            confirmed_highs.append((i, float(resistance_values[i])))
        if not pd.isna(support_values[i]):
            confirmed_lows.append((i, float(support_values[i])))

        if has_atr and len(confirmed_highs) >= 2:
            (idx1, p1), (idx2, p2) = confirmed_highs[-2], confirmed_highs[-1]
            between = min((p for j, p in confirmed_lows if idx1 < j < idx2), default=None)
            columns["pattern_double_top"][i] = _double_pattern(p1, p2, between, stop_f)

        if has_atr and len(confirmed_lows) >= 2:
            (idx1, p1), (idx2, p2) = confirmed_lows[-2], confirmed_lows[-1]
            between = max((p for j, p in confirmed_highs if idx1 < j < idx2), default=None)
            columns["pattern_double_bottom"][i] = _double_pattern(p1, p2, between, stop_f)

        columns["pattern_triangle"][i] = _triangle(
            [p for _, p in confirmed_highs[-2:]], [p for _, p in confirmed_lows[-2:]]
        )

        if has_atr and i >= FLAG_IMPULSE_BARS + FLAG_CONSOLIDATION_BARS:
            impulse_start = float(close.iloc[i - FLAG_IMPULSE_BARS - FLAG_CONSOLIDATION_BARS])
            impulse_end = float(close.iloc[i - FLAG_CONSOLIDATION_BARS])
            impulse_size = impulse_end - impulse_start
            consolidation = close.iloc[i - FLAG_CONSOLIDATION_BARS : i + 1]
            consolidation_range = float(consolidation.max() - consolidation.min())
            impulse_big_enough = abs(impulse_size) >= FLAG_IMPULSE_MIN_ATR * stop_f
            tight_consolidation = consolidation_range <= (
                FLAG_CONSOLIDATION_MAX_FRACTION_OF_IMPULSE * abs(impulse_size)
            )
            if impulse_big_enough and tight_consolidation:
                if impulse_size > 0:
                    columns["pattern_flag_bullish"][i] = True
                else:
                    columns["pattern_flag_bearish"][i] = True

        if has_atr and confirmed_highs:
            level_bar, level = confirmed_highs[-1]
            window_start = max(level_bar, i - RETEST_MAX_BARS)
            broken = level + DOUBLE_LEVEL_TOLERANCE_ATR * stop_f
            broke_out = (close.iloc[window_start:i] > broken).any()
            if broke_out and abs(price - level) <= RETEST_PROXIMITY_ATR * stop_f and price >= level:
                columns["pattern_breakout_retest_up"][i] = True

        if has_atr and confirmed_lows:
            level_bar, level = confirmed_lows[-1]
            window_start = max(level_bar, i - RETEST_MAX_BARS)
            broken = level - DOUBLE_LEVEL_TOLERANCE_ATR * stop_f
            broke_out = (close.iloc[window_start:i] < broken).any()
            if broke_out and abs(price - level) <= RETEST_PROXIMITY_ATR * stop_f and price <= level:
                columns["pattern_breakout_retest_down"][i] = True

        if i >= RANGE_MIN_BARS - 1 and confirmed_highs and confirmed_lows:
            recent_res = confirmed_highs[-1][1]
            recent_sup = confirmed_lows[-1][1]
            window = trigger.iloc[i - RANGE_MIN_BARS + 1 : i + 1]
            columns["pattern_range"][i] = bool(
                (window["high"] <= recent_res).all() and (window["low"] >= recent_sup).all()
            )

    return pd.DataFrame(columns, index=trigger.index)
