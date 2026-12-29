"""Market-structure features: higher/lower highs and lows, support and
resistance (number of touches, distance). Built on the same confirmed
swing-level infrastructure as `pulse.strategy.levels` (same point-in-time
discipline: a level only counts once actually confirmed).
"""

import pandas as pd

from pulse.strategy import indicators
from pulse.strategy.levels import LEVEL_PROXIMITY_ATR, swing_levels

ATR_PERIOD = 14


def structure_features(trigger: pd.DataFrame, *, atr_period: int = ATR_PERIOD) -> pd.DataFrame:
    """One row per bar in `trigger`, columns:

    - `structure_higher_high` / `structure_higher_low` / `structure_
      lower_high` / `structure_lower_low`: is the most recently
      confirmed swing high (low) above/below the one before it.
    - `structure_nearest_resistance_distance_atr` / `..._support_...`:
      (level - price) / ATR for resistance, (price - level) / ATR for
      support, using the nearest confirmed level on each side. NaN
      until a level on that side has been confirmed at all.
    - `structure_resistance_touch_count` / `..._support_...`: how many
      times price has come within `LEVEL_PROXIMITY_ATR` of the
      CURRENT nearest level, counting only bars up to and including
      this one -- resets to 0 whenever the nearest level itself
      changes (a touch of the old level doesn't count toward the new
      one).
    """
    high, low, close = trigger["high"], trigger["low"], trigger["close"]
    atr = indicators.atr(high, low, close, atr_period)
    resistance, support = swing_levels(high, low)
    resistance_values = resistance.to_numpy()
    support_values = support.to_numpy()
    high_values = high.to_numpy()
    low_values = low.to_numpy()

    n = len(trigger)
    higher_high = [False] * n
    higher_low = [False] * n
    lower_high = [False] * n
    lower_low = [False] * n
    res_distance_atr = [float("nan")] * n
    sup_distance_atr = [float("nan")] * n
    res_touch_count = [0] * n
    sup_touch_count = [0] * n

    confirmed_highs: list[float] = []
    confirmed_lows: list[float] = []
    current_res_touches = 0
    current_sup_touches = 0

    for i in range(n):
        if not pd.isna(resistance_values[i]):
            confirmed_highs.append(float(resistance_values[i]))
            current_res_touches = 0  # a brand new level: past touches don't carry over
        if not pd.isna(support_values[i]):
            confirmed_lows.append(float(support_values[i]))
            current_sup_touches = 0

        if len(confirmed_highs) >= 2:
            if confirmed_highs[-1] > confirmed_highs[-2]:
                higher_high[i] = True
            elif confirmed_highs[-1] < confirmed_highs[-2]:
                lower_high[i] = True
        if len(confirmed_lows) >= 2:
            if confirmed_lows[-1] > confirmed_lows[-2]:
                higher_low[i] = True
            elif confirmed_lows[-1] < confirmed_lows[-2]:
                lower_low[i] = True

        stop = atr.iloc[i]
        has_atr = pd.notna(stop) and stop > 0
        stop_f = float(stop) if has_atr else None

        if confirmed_highs and has_atr:
            level = confirmed_highs[-1]
            res_distance_atr[i] = (level - float(close.iloc[i])) / stop_f
            if float(high_values[i]) >= level - LEVEL_PROXIMITY_ATR * stop_f:
                current_res_touches += 1
            res_touch_count[i] = current_res_touches

        if confirmed_lows and has_atr:
            level = confirmed_lows[-1]
            sup_distance_atr[i] = (float(close.iloc[i]) - level) / stop_f
            if float(low_values[i]) <= level + LEVEL_PROXIMITY_ATR * stop_f:
                current_sup_touches += 1
            sup_touch_count[i] = current_sup_touches

    return pd.DataFrame(
        {
            "structure_higher_high": higher_high,
            "structure_higher_low": higher_low,
            "structure_lower_high": lower_high,
            "structure_lower_low": lower_low,
            "structure_nearest_resistance_distance_atr": res_distance_atr,
            "structure_nearest_support_distance_atr": sup_distance_atr,
            "structure_resistance_touch_count": res_touch_count,
            "structure_support_touch_count": sup_touch_count,
        },
        index=trigger.index,
    )
