from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from pulse.strategy import indicators


def _minute_index(n: int, start: datetime = datetime(2024, 1, 2, tzinfo=UTC)) -> pd.DatetimeIndex:
    return pd.DatetimeIndex([start + timedelta(minutes=i) for i in range(n)])


def test_ema_matches_manual_recursive_formula():
    close = pd.Series([1.0, 2.0, 3.0, 4.0, 5.0], index=_minute_index(5))
    span = 3
    alpha = 2.0 / (span + 1)

    expected = [1.0]
    for price in close.iloc[1:]:
        expected.append(alpha * price + (1 - alpha) * expected[-1])

    result = indicators.ema(close, span)
    assert result.tolist() == pytest.approx(expected)


def test_rsi_is_100_when_every_move_is_a_gain():
    close = pd.Series([float(i) for i in range(1, 20)], index=_minute_index(19))
    result = indicators.rsi(close, period=14)
    assert result.iloc[-1] == pytest.approx(100.0)


def test_rsi_is_0_when_every_move_is_a_loss():
    close = pd.Series([float(i) for i in range(20, 1, -1)], index=_minute_index(19))
    result = indicators.rsi(close, period=14)
    assert result.iloc[-1] == pytest.approx(0.0)


def test_atr_of_a_constant_true_range_series_converges_to_that_range():
    n = 60
    idx = _minute_index(n)
    close = pd.Series([100.0] * n, index=idx)
    high = pd.Series([101.0] * n, index=idx)
    low = pd.Series([99.0] * n, index=idx)

    result = indicators.atr(high, low, close, period=14)
    assert result.iloc[-1] == pytest.approx(2.0, abs=1e-6)


def test_bollinger_bands_bracket_a_two_level_series_by_two_std():
    close = pd.Series([10.0, 20.0] * 10, index=_minute_index(20))
    bands = indicators.bollinger(close, period=20, num_std=2.0)

    mid = bands["mid"].iloc[-1]
    std = close.rolling(20).std(ddof=0).iloc[-1]
    assert mid == pytest.approx(15.0)
    assert bands["upper"].iloc[-1] == pytest.approx(mid + 2.0 * std)
    assert bands["lower"].iloc[-1] == pytest.approx(mid - 2.0 * std)


def test_adx_is_high_for_a_strong_steady_uptrend():
    n = 60
    idx = _minute_index(n)
    close = pd.Series([100.0 + i for i in range(n)], index=idx)
    high = close + 0.5
    low = close - 0.5

    result = indicators.adx(high, low, close, period=14)

    assert result["plus_di"].iloc[-1] > result["minus_di"].iloc[-1]
    assert result["adx"].iloc[-1] > 50.0


def test_donchian_channel_excludes_the_current_bar():
    # A single large spike at bar 10 must not appear in that same bar's
    # own channel -- only in later bars' channels.
    n = 25
    idx = _minute_index(n)
    high = pd.Series([100.0] * n, index=idx)
    low = pd.Series([99.0] * n, index=idx)
    high.iloc[10] = 500.0

    channel = indicators.donchian(high, low, period=5)

    assert channel["upper"].iloc[10] < 500.0  # the spike bar's own channel is unaffected
    assert channel["upper"].iloc[11] == pytest.approx(500.0)  # it shows up from the next bar on


def test_donchian_breakout_is_detectable_against_the_shifted_channel():
    n = 30
    idx = _minute_index(n)
    high = pd.Series([100.0] * n, index=idx)
    low = pd.Series([95.0] * n, index=idx)
    close = pd.Series([97.0] * n, index=idx)
    close.iloc[20] = 150.0  # breaks well above the prior 10-bar high of 100

    channel = indicators.donchian(high, low, period=10)
    breakout = close > channel["upper"]

    assert breakout.iloc[20]
    assert not breakout.iloc[:20].any()


def test_session_high_at_a_mid_session_bar_does_not_see_a_later_higher_bar():
    idx = _minute_index(10)
    high = pd.Series([100.0] * 10, index=idx)
    low = pd.Series([99.0] * 10, index=idx)
    close = pd.Series([99.5] * 10, index=idx)
    high.iloc[8] = 200.0  # a late spike, well after the midpoint

    levels = indicators.session_levels(high, low, close)

    assert levels["session_high"].iloc[4] == pytest.approx(100.0)  # unaware of the later spike
    assert levels["session_high"].iloc[9] == pytest.approx(200.0)  # reflects it once it happened


def test_session_levels_prior_session_uses_the_fully_closed_previous_day():
    day1 = _minute_index(3, start=datetime(2024, 1, 2, 10, 0, tzinfo=UTC))
    day2 = _minute_index(3, start=datetime(2024, 1, 3, 10, 0, tzinfo=UTC))
    idx = day1.append(day2)

    high = pd.Series([10.0, 20.0, 15.0, 5.0, 6.0, 7.0], index=idx)
    low = pd.Series([9.0, 19.0, 14.0, 4.0, 5.0, 6.0], index=idx)
    close = pd.Series([9.5, 19.5, 14.5, 4.5, 5.5, 6.5], index=idx)

    levels = indicators.session_levels(high, low, close)

    assert np.isnan(levels["prior_session_high"].iloc[0])  # no prior day at all
    # every bar of day 2 sees day 1's fully-closed high (20.0), not day 2's own data
    prior_on_day2 = levels["prior_session_high"].iloc[3:].tolist()
    assert prior_on_day2 == pytest.approx([20.0, 20.0, 20.0])


def test_vwap_resets_at_each_session_boundary():
    day1 = _minute_index(2, start=datetime(2024, 1, 2, 10, 0, tzinfo=UTC))
    day2 = _minute_index(2, start=datetime(2024, 1, 3, 10, 0, tzinfo=UTC))
    idx = day1.append(day2)

    high = pd.Series([10.0, 10.0, 20.0, 20.0], index=idx)
    low = pd.Series([10.0, 10.0, 20.0, 20.0], index=idx)
    close = pd.Series([10.0, 10.0, 20.0, 20.0], index=idx)
    volume = pd.Series([1.0, 1.0, 1.0, 1.0], index=idx)

    result = indicators.vwap_session(high, low, close, volume)

    assert result.iloc[1] == pytest.approx(10.0)
    assert result.iloc[2] == pytest.approx(20.0)  # reset, not pulled toward day 1's 10.0


def test_macd_line_is_the_fast_minus_slow_ema():
    close = pd.Series([float(i) for i in range(1, 60)], index=_minute_index(59))
    result = indicators.macd(close, fast=12, slow=26, signal=9)
    expected_macd_line = indicators.ema(close, 12) - indicators.ema(close, 26)
    assert result["macd"].tolist() == pytest.approx(expected_macd_line.tolist())


def test_macd_histogram_is_macd_minus_signal():
    close = pd.Series([float(i) for i in range(1, 60)], index=_minute_index(59))
    result = indicators.macd(close)
    expected_histogram = result["macd"] - result["signal"]
    assert result["histogram"].tolist() == pytest.approx(expected_histogram.tolist())
