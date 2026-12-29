from datetime import UTC, datetime, timedelta

import pandas as pd

from pulse.ml import candlesticks


def _frame(rows: list[tuple[float, float, float, float]]) -> pd.DataFrame:
    start = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
    idx = [start + timedelta(minutes=5 * i) for i in range(len(rows))]
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx)
    return df


def test_doji_flags_a_tiny_body_in_a_wide_range():
    df = _frame([(100.0, 110.0, 90.0, 100.5)])  # body=0.5, range=20 -> 2.5%
    result = candlesticks.doji(df["open"], df["high"], df["low"], df["close"])
    assert bool(result.iloc[0]) is True


def test_doji_does_not_flag_a_strong_directional_bar():
    df = _frame([(100.0, 110.0, 99.0, 109.0)])  # body=9, range=11 -> 82%
    result = candlesticks.doji(df["open"], df["high"], df["low"], df["close"])
    assert bool(result.iloc[0]) is False


def test_hammer_flags_a_long_lower_wick_small_top_body():
    # small body near the top (104-105), long lower wick (down to 90), no upper wick
    df = _frame([(104.0, 105.0, 90.0, 105.0)])
    result = candlesticks.hammer(df["open"], df["high"], df["low"], df["close"])
    assert bool(result.iloc[0]) is True


def test_shooting_star_flags_a_long_upper_wick_small_bottom_body():
    df = _frame([(96.0, 110.0, 95.0, 95.0)])
    result = candlesticks.shooting_star(df["open"], df["high"], df["low"], df["close"])
    assert bool(result.iloc[0]) is True


def test_pin_bar_is_true_for_either_a_hammer_or_a_shooting_star():
    df = _frame(
        [(104.0, 105.0, 90.0, 105.0), (96.0, 110.0, 95.0, 95.0), (100.0, 101.0, 99.0, 100.5)]
    )
    result = candlesticks.pin_bar(df["open"], df["high"], df["low"], df["close"])
    assert result.tolist() == [True, True, False]


def test_bullish_engulfing_detects_a_full_body_reversal():
    df = _frame([(105.0, 106.0, 99.0, 100.0), (99.5, 110.0, 99.0, 106.0)])
    result = candlesticks.bullish_engulfing(df["open"], df["high"], df["low"], df["close"])
    assert result.tolist() == [False, True]


def test_bearish_engulfing_detects_a_full_body_reversal():
    df = _frame([(100.0, 106.0, 99.0, 105.0), (106.0, 107.0, 95.0, 99.0)])
    result = candlesticks.bearish_engulfing(df["open"], df["high"], df["low"], df["close"])
    assert result.tolist() == [False, True]


def test_inside_bar_is_fully_contained_within_the_previous_bar():
    df = _frame([(100.0, 110.0, 90.0, 105.0), (102.0, 108.0, 95.0, 103.0)])
    result = candlesticks.inside_bar(df["open"], df["high"], df["low"], df["close"])
    assert result.tolist() == [False, True]


def test_inside_bar_is_false_when_the_bar_pokes_outside():
    df = _frame([(100.0, 110.0, 90.0, 105.0), (102.0, 112.0, 95.0, 103.0)])  # high exceeds prior
    result = candlesticks.inside_bar(df["open"], df["high"], df["low"], df["close"])
    assert result.tolist() == [False, False]


def test_candlestick_features_returns_every_column():
    df = _frame([(104.0, 105.0, 90.0, 105.0)])
    result = candlesticks.candlestick_features(df["open"], df["high"], df["low"], df["close"])
    assert set(result.columns) == {
        "candle_doji", "candle_hammer", "candle_shooting_star", "candle_pin_bar",
        "candle_bullish_engulfing", "candle_bearish_engulfing", "candle_inside_bar",
    }
