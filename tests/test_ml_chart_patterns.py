from datetime import UTC, datetime

import pandas as pd

from pulse.ml.chart_patterns import (
    FLAG_CONSOLIDATION_BARS,
    FLAG_IMPULSE_BARS,
    chart_pattern_features,
)
from pulse.strategy.levels import PIVOT_LOOKAHEAD, PIVOT_LOOKBACK

DAY1 = datetime(2026, 1, 1, tzinfo=UTC)


def _flat_frame(n: int, price: float = 100.0) -> pd.DataFrame:
    idx = pd.date_range(DAY1, periods=n, freq="5min", tz=UTC)
    base = [price + 0.001 * i for i in range(n)]  # unique, no accidental pivot ties
    high = pd.Series(base, index=idx)
    low = high - 1.0
    close = high - 0.5
    open_ = close
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close})


def test_returns_every_expected_column():
    trigger = _flat_frame(80)
    result = chart_pattern_features(trigger)
    assert set(result.columns) == {
        "pattern_double_top", "pattern_double_bottom", "pattern_triangle",
        "pattern_flag_bullish", "pattern_flag_bearish",
        "pattern_breakout_retest_up", "pattern_breakout_retest_down", "pattern_range",
    }
    assert len(result) == len(trigger)


def test_a_flat_market_never_flags_a_flag():
    trigger = _flat_frame(80)
    result = chart_pattern_features(trigger)
    assert not result["pattern_flag_bullish"].any()
    assert not result["pattern_flag_bearish"].any()


def test_a_strong_impulse_then_tight_consolidation_is_a_bullish_flag():
    n = 80
    trigger = _flat_frame(n)
    impulse_start = 30
    impulse_end = impulse_start + FLAG_IMPULSE_BARS
    # A strong, clean impulse up.
    for j, i in enumerate(range(impulse_start, impulse_end + 1)):
        price = 100.0 + j * 2.0
        trigger.iloc[i] = [price, price + 0.5, price - 0.5, price]
    # Then a tight consolidation right after it.
    consolidation_price = float(trigger["close"].iloc[impulse_end])
    for i in range(impulse_end + 1, impulse_end + 1 + FLAG_CONSOLIDATION_BARS):
        trigger.iloc[i] = [
            consolidation_price, consolidation_price + 0.1, consolidation_price - 0.1,
            consolidation_price,
        ]

    result = chart_pattern_features(trigger)
    check_at = impulse_end + FLAG_CONSOLIDATION_BARS
    assert bool(result["pattern_flag_bullish"].iloc[check_at]) is True


def test_a_long_quiet_stretch_between_two_levels_is_a_range():
    n = 100
    trigger = _flat_frame(n)
    # One clean resistance pivot, one clean support pivot, far enough
    # apart that both are confirmed, followed by a long quiet stretch
    # that stays strictly between them.
    res_idx, sup_idx = 10, 20
    trigger.iloc[res_idx] = [120.0, 120.0, 119.0, 119.5]
    trigger.iloc[sup_idx] = [80.0, 81.0, 80.0, 80.5]
    support_confirmed_at = sup_idx + PIVOT_LOOKAHEAD

    result = chart_pattern_features(trigger)
    last = n - 1
    assert bool(result["pattern_range"].iloc[last]) is True
    # Can't legitimately be a "range between the two levels" before
    # the second of those two levels even exists yet.
    assert not result["pattern_range"].iloc[:support_confirmed_at].any()


def test_two_similar_confirmed_peaks_with_a_real_dip_between_is_a_double_top():
    n = 120
    trigger = _flat_frame(n)
    peak1_idx = 10
    trough_idx = 30
    peak2_idx = 50
    trigger.iloc[peak1_idx] = [130.0, 130.0, 129.0, 129.5]
    # high stays near the flat baseline (never a spurious resistance
    # pivot of its own), only low dips to make a real neckline.
    trigger.iloc[trough_idx] = [99.5, 99.6, 95.0, 99.0]
    trigger.iloc[peak2_idx] = [130.2, 130.2, 129.0, 129.5]  # nearly the same price as peak 1

    result = chart_pattern_features(trigger)
    confirmed_at = peak2_idx + PIVOT_LOOKAHEAD
    assert bool(result["pattern_double_top"].iloc[confirmed_at]) is True


def test_nothing_is_flagged_before_pivots_are_actually_confirmed():
    n = 120
    trigger = _flat_frame(n)
    peak1_idx = 10
    trough_idx = 30
    peak2_idx = 50
    trigger.iloc[peak1_idx] = [130.0, 130.0, 129.0, 129.5]
    trigger.iloc[trough_idx] = [99.5, 99.6, 95.0, 99.0]
    trigger.iloc[peak2_idx] = [130.2, 130.2, 129.0, 129.5]

    result = chart_pattern_features(trigger)
    confirmed_at = peak2_idx + PIVOT_LOOKAHEAD
    # Strictly before the second peak is even confirmed, double_top
    # cannot legitimately be true yet.
    assert not result["pattern_double_top"].iloc[:confirmed_at].any()


def test_does_not_crash_on_a_short_frame_with_no_confirmed_pivots_yet():
    trigger = _flat_frame(PIVOT_LOOKBACK + PIVOT_LOOKAHEAD)  # too short to confirm anything
    result = chart_pattern_features(trigger)
    assert not result.to_numpy().any()
