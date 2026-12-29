from datetime import UTC, datetime

import pandas as pd
import pytest

from pulse.ml.timeframe_indicators import timeframe_indicator_features

DAY1 = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)


def _m5_trigger(n: int = 48) -> pd.DataFrame:
    idx = pd.date_range(DAY1, periods=n, freq="5min", tz=UTC)
    base = [2000.0 + 0.1 * i for i in range(n)]
    high = pd.Series(base, index=idx)
    low = high - 1.0
    close = high - 0.5
    return pd.DataFrame({"open": close, "high": high, "low": low, "close": close})


def _h1_ohlc(n_hours: int = 4) -> pd.DataFrame:
    idx = pd.date_range(DAY1, periods=n_hours, freq="1h", tz=UTC)
    base = [2000.0 + 10.0 * i for i in range(n_hours)]
    high = pd.Series(base, index=idx)
    low = high - 5.0
    close = high - 2.0
    return pd.DataFrame({"open": close, "high": high, "low": low, "close": close})


def test_columns_are_prefixed():
    trigger = _m5_trigger(12)
    result = timeframe_indicator_features(
        trigger.index, trigger, prefix="m5", is_trigger_timeframe=True
    )
    assert all(col.startswith("m5_") for col in result.columns)
    assert "m5_ema_20" in result.columns
    assert "m5_rsi" in result.columns
    assert "m5_macd" in result.columns
    assert "m5_atr" in result.columns
    assert "m5_adx" in result.columns
    assert "m5_bollinger_mid" in result.columns
    assert "m5_donchian_upper" in result.columns


def test_trigger_timeframe_indicators_align_one_to_one():
    trigger = _m5_trigger(48)
    result = timeframe_indicator_features(
        trigger.index, trigger, prefix="m5", is_trigger_timeframe=True
    )
    from pulse.strategy import indicators

    expected_ema20 = indicators.ema(trigger["close"], 20)
    assert result["m5_ema_20"].tolist() == pytest.approx(expected_ema20.tolist(), nan_ok=True)


def test_a_higher_timeframes_still_forming_bar_never_leaks_in():
    trigger = _m5_trigger(48)  # 4 hours of M5 bars, aligned with 4 H1 bars
    h1 = _h1_ohlc(4)
    result = timeframe_indicator_features(trigger.index, h1, prefix="h1")

    # The H1 bar starting at hour 1 (01:00) is still forming throughout
    # 01:00-01:55 -- its own EMA value must not appear there; only the
    # PRIOR (hour-0) bar's EMA is knowable during that window.
    from pulse.strategy import indicators as ind_mod

    h1_raw_ema20 = ind_mod.ema(h1["close"], 20)
    still_forming_window = trigger.index[(trigger.index >= DAY1.replace(hour=1)) & (
        trigger.index < DAY1.replace(hour=2)
    )]
    for ts in still_forming_window:
        assert result.loc[ts, "h1_ema_20"] == pytest.approx(h1_raw_ema20.iloc[0])


def test_the_h1_value_updates_only_once_that_bar_has_actually_closed():
    trigger = _m5_trigger(48)
    h1 = _h1_ohlc(4)
    result = timeframe_indicator_features(trigger.index, h1, prefix="h1")

    from pulse.strategy import indicators as ind_mod

    h1_raw_ema20 = ind_mod.ema(h1["close"], 20)
    # At 02:00 (the moment the hour-1 bar has just closed), the M5
    # bar's own feature must reflect hour-1's EMA, not hour-0's.
    at_0200 = DAY1.replace(hour=2)
    assert result.loc[at_0200, "h1_ema_20"] == pytest.approx(h1_raw_ema20.iloc[1])
