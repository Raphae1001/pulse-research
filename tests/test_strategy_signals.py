from datetime import UTC, datetime, timedelta

import pandas as pd

from pulse.strategy.signals import (
    as_of_last_closed,
    generate_breakout_retest_signals,
    generate_trend_pullback_signals,
    generate_volatility_expansion_signals,
    mid_ohlc,
)


def _m5_index(n: int, start: datetime = datetime(2024, 1, 2, 9, 0, tzinfo=UTC)) -> pd.DatetimeIndex:
    return pd.DatetimeIndex([start + timedelta(minutes=5 * i) for i in range(n)])


def _h1_index(n: int, start: datetime = datetime(2024, 1, 2, 9, 0, tzinfo=UTC)) -> pd.DatetimeIndex:
    return pd.DatetimeIndex([start + timedelta(hours=i) for i in range(n)])


def _flat_ohlc(index: pd.DatetimeIndex, level: float = 100.0) -> pd.DataFrame:
    return pd.DataFrame(
        {"open": level, "high": level + 0.1, "low": level - 0.1, "close": level}, index=index
    )


def test_mid_ohlc_averages_bid_and_ask():
    idx = _m5_index(2)
    result = mid_ohlc(
        open_bid=pd.Series([10.0, 11.0], index=idx),
        high_bid=pd.Series([10.5, 11.5], index=idx),
        low_bid=pd.Series([9.5, 10.5], index=idx),
        close_bid=pd.Series([10.2, 11.2], index=idx),
        open_ask=pd.Series([10.2, 11.2], index=idx),
        high_ask=pd.Series([10.7, 11.7], index=idx),
        low_ask=pd.Series([9.7, 10.7], index=idx),
        close_ask=pd.Series([10.4, 11.4], index=idx),
    )
    assert result["open"].iloc[0] == 10.1
    assert result["close"].iloc[0] == 10.3


def test_mid_ohlc_falls_back_to_bid_when_ask_is_unobserved():
    """A bid-only histdata.com CSV bar has no ask at all (see
    csv_importer.py) -- mid must not become NaN for the entire
    CSV-covered era, it should just fall back to the bid price.
    """
    idx = _m5_index(2)
    result = mid_ohlc(
        open_bid=pd.Series([10.0, 11.0], index=idx),
        high_bid=pd.Series([10.5, 11.5], index=idx),
        low_bid=pd.Series([9.5, 10.5], index=idx),
        close_bid=pd.Series([10.2, 11.2], index=idx),
        open_ask=pd.Series([None, 11.2], index=idx, dtype=float),
        high_ask=pd.Series([None, 11.7], index=idx, dtype=float),
        low_ask=pd.Series([None, 10.7], index=idx, dtype=float),
        close_ask=pd.Series([None, 11.4], index=idx, dtype=float),
    )
    assert result["open"].iloc[0] == 10.0  # bid-only bar: falls back to bid
    assert result["close"].iloc[0] == 10.2
    assert result["open"].iloc[1] == 11.1  # both sides observed: real average


def test_as_of_last_closed_never_leaks_the_still_open_higher_timeframe_bar():
    h1_index = _h1_index(3)  # bars labeled 09:00, 10:00, 11:00 (left-closed)
    # The 10:00 H1 bar's own value only becomes knowable once it closes at 11:00.
    h1_value = pd.Series([False, True, False], index=h1_index)

    m5_index = _m5_index(24, start=datetime(2024, 1, 2, 9, 0, tzinfo=UTC))  # 09:00 .. 10:55
    result = as_of_last_closed(h1_value, m5_index)

    # Every M5 bar inside the still-open 10:00-11:00 H1 bar must see the
    # *09:00* bar's value (False), not the in-progress 10:00 bar's (True).
    within_10_to_11 = (m5_index >= datetime(2024, 1, 2, 10, 0, tzinfo=UTC)) & (
        m5_index < datetime(2024, 1, 2, 11, 0, tzinfo=UTC)
    )
    assert not result[within_10_to_11].any()

    # The 09:00-10:00 bars see nothing yet (no H1 bar has closed before 09:00).
    before_10 = m5_index < datetime(2024, 1, 2, 10, 0, tzinfo=UTC)
    assert result[before_10].isna().all()


def test_trend_pullback_fires_long_on_an_uptrend_pullback_and_resume():
    filter_idx = _h1_index(260)
    filter_ = pd.DataFrame({"close": [100.0 + 0.5 * i for i in range(260)]}, index=filter_idx)
    filter_["open"] = filter_["close"]
    filter_["high"] = filter_["close"] + 0.1
    filter_["low"] = filter_["close"] - 0.1

    n = 60
    trigger_idx = _m5_index(n)
    close = [100.0 + 0.3 * i for i in range(40)]  # rise
    close += [close[-1]] * 10  # flatten, letting the fast EMA catch up to price
    close += [close[-1] - 0.5, close[-1] - 1.0, close[-1] - 1.5]  # dip through the EMA
    close += [close[-1] + 0.3 * i for i in range(1, n - 52)]  # resume
    trigger = pd.DataFrame({"close": close}, index=trigger_idx)
    trigger["open"] = trigger["close"]
    trigger["high"] = trigger["close"] + 0.05
    trigger["low"] = trigger["close"] - 0.05

    signals = generate_trend_pullback_signals(trigger, filter_)

    assert any(s.direction == "long" for s in signals)
    assert all(s.strategy == "trend_pullback" for s in signals)
    assert all(s.stop_distance > 0 for s in signals)


def test_trend_pullback_is_silent_on_a_flat_market():
    filter_ = _flat_ohlc(_h1_index(260))
    trigger = _flat_ohlc(_m5_index(60))

    signals = generate_trend_pullback_signals(trigger, filter_)

    assert signals == []


def test_breakout_retest_fires_on_a_clean_breakout_and_held_retest():
    trigger_start = datetime(2024, 1, 2, 9, 0, tzinfo=UTC)
    # The filter timeframe starts well before the trigger window so its
    # ADX has already warmed up by the time the trigger window begins.
    filter_idx = _h1_index(30, start=trigger_start - timedelta(hours=25))
    filter_close = [100.0 + i * 0.5 for i in range(30)]
    filter_ = pd.DataFrame(
        {
            "close": filter_close,
            "open": filter_close,
            "high": [c + 0.3 for c in filter_close],
            "low": [c - 0.3 for c in filter_close],
        },
        index=filter_idx,
    )

    n = 40
    trigger_idx = _m5_index(n, start=trigger_start)
    close = [100.0] * 25 + [112.0, 111.0, 110.5, 110.8, 111.5] + [112.0] * (n - 30)
    trigger = pd.DataFrame({"close": close}, index=trigger_idx)
    trigger["open"] = trigger["close"]
    trigger["high"] = trigger["close"] + 0.2
    trigger["low"] = trigger["close"] - 0.2
    # the retest bar (index 27) actually dips down to the broken level (~100)
    trigger.loc[trigger_idx[27], "low"] = 100.3

    signals = generate_breakout_retest_signals(trigger, filter_, adx_threshold=5.0)

    assert any(s.direction == "long" and s.strategy == "breakout_retest" for s in signals)


def test_volatility_expansion_fires_on_a_squeeze_followed_by_a_wide_bar():
    n = 45
    trigger_idx = _m5_index(n)
    close = [100.0 + (0.01 if i % 2 == 0 else -0.01) for i in range(n - 1)] + [105.0]
    trigger = pd.DataFrame({"close": close}, index=trigger_idx)
    trigger["open"] = [100.0] * (n - 1) + [100.0]
    trigger["high"] = [c + 0.02 for c in close[:-1]] + [105.2]
    trigger["low"] = [c - 0.02 for c in close[:-1]] + [99.8]

    signals = generate_volatility_expansion_signals(trigger, filter_=trigger)

    assert any(s.strategy == "volatility_expansion" and s.direction == "long" for s in signals)
