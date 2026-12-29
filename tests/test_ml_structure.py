from datetime import UTC, datetime

import pandas as pd
import pytest

from pulse.ml.structure import structure_features
from pulse.strategy.levels import PIVOT_LOOKAHEAD

DAY1 = datetime(2026, 1, 1, tzinfo=UTC)


def _flat_frame(n: int, price: float = 100.0) -> pd.DataFrame:
    idx = pd.date_range(DAY1, periods=n, freq="5min", tz=UTC)
    base = [price + 0.001 * i for i in range(n)]
    high = pd.Series(base, index=idx)
    low = high - 1.0
    close = high - 0.5
    return pd.DataFrame({"open": close, "high": high, "low": low, "close": close})


def test_a_second_higher_peak_is_flagged_a_higher_high():
    n = 100
    trigger = _flat_frame(n)
    trigger.iloc[10] = [120.0, 120.0, 119.0, 119.5]
    trigger.iloc[50] = [130.0, 130.0, 129.0, 129.5]  # clearly higher than the first peak
    result = structure_features(trigger)
    confirmed_at = 50 + PIVOT_LOOKAHEAD
    assert bool(result["structure_higher_high"].iloc[confirmed_at]) is True
    assert bool(result["structure_lower_high"].iloc[confirmed_at]) is False


def test_a_second_lower_trough_is_flagged_a_lower_low():
    n = 100
    trigger = _flat_frame(n)
    trigger.iloc[10] = [80.0, 81.0, 80.0, 80.5]
    trigger.iloc[50] = [70.0, 71.0, 70.0, 70.5]  # clearly lower than the first trough
    result = structure_features(trigger)
    confirmed_at = 50 + PIVOT_LOOKAHEAD
    assert bool(result["structure_lower_low"].iloc[confirmed_at]) is True
    assert bool(result["structure_higher_low"].iloc[confirmed_at]) is False


def test_nothing_is_flagged_before_two_pivots_on_the_same_side_exist():
    n = 100
    trigger = _flat_frame(n)
    trigger.iloc[50] = [130.0, 130.0, 129.0, 129.5]  # only ONE confirmed high, ever
    result = structure_features(trigger)
    assert not result["structure_higher_high"].any()
    assert not result["structure_lower_high"].any()


def test_distance_to_resistance_is_nan_until_one_is_confirmed():
    n = 60
    trigger = _flat_frame(n)
    trigger.iloc[10] = [120.0, 120.0, 119.0, 119.5]
    result = structure_features(trigger)
    confirmed_at = 10 + PIVOT_LOOKAHEAD
    assert result["structure_nearest_resistance_distance_atr"].iloc[:confirmed_at].isna().all()
    assert result["structure_nearest_resistance_distance_atr"].iloc[confirmed_at] == pytest.approx(
        (120.0 - float(trigger["close"].iloc[confirmed_at])) / _atr_at(trigger, confirmed_at)
    )


def test_resistance_touch_count_increments_on_a_touch_and_resets_on_a_new_level():
    n = 100
    trigger = _flat_frame(n)
    trigger.iloc[10] = [120.0, 120.0, 119.0, 119.5]
    confirmed_at = 10 + PIVOT_LOOKAHEAD
    touch_at = confirmed_at + 3
    trigger.iloc[touch_at] = [119.9, 119.95, 119.0, 119.9]

    result = structure_features(trigger)
    assert result["structure_resistance_touch_count"].iloc[confirmed_at] == 0
    assert result["structure_resistance_touch_count"].iloc[touch_at] >= 1
    assert (
        result["structure_resistance_touch_count"].iloc[touch_at]
        > result["structure_resistance_touch_count"].iloc[touch_at - 1]
    )

    # A brand-new, much higher resistance resets the counter.
    trigger.iloc[50] = [150.0, 150.0, 149.0, 149.5]
    new_confirmed_at = 50 + PIVOT_LOOKAHEAD
    result2 = structure_features(trigger)
    assert result2["structure_resistance_touch_count"].iloc[new_confirmed_at] <= 1


def _atr_at(trigger: pd.DataFrame, i: int) -> float:
    from pulse.strategy import indicators

    atr = indicators.atr(trigger["high"], trigger["low"], trigger["close"], 14)
    return float(atr.iloc[i])
