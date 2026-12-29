from datetime import UTC, datetime

import pandas as pd
import pytest

from pulse.ml.context import context_features

DAY1 = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)  # a Monday


def _frame(n: int, freq: str = "5min", price: float = 2000.0) -> pd.DataFrame:
    idx = pd.date_range(DAY1, periods=n, freq=freq, tz=UTC)
    base = [price + 0.01 * i for i in range(n)]
    high = pd.Series(base, index=idx)
    low = high - 1.0
    close = high - 0.5
    return pd.DataFrame({"open": close, "high": high, "low": low, "close": close})


def test_hour_and_day_of_week_match_the_index():
    trigger = _frame(300)
    result = context_features(trigger)
    assert result["ctx_hour_utc"].iloc[0] == 0
    assert result["ctx_hour_utc"].iloc[12] == 1  # 12 * 5min = 1h later
    assert result["ctx_day_of_week"].iloc[0] == 0  # Monday


def test_session_flags_are_mutually_sensible_at_known_hours():
    idx = pd.date_range(DAY1, periods=24, freq="1h", tz=UTC)
    trigger = pd.DataFrame(
        {"open": 2000.0, "high": 2001.0, "low": 1999.0, "close": 2000.0}, index=idx
    )
    result = context_features(trigger)
    assert bool(result["ctx_session_asian"].iloc[3]) is True  # 03:00 UTC
    assert bool(result["ctx_session_asian"].iloc[10]) is False
    assert bool(result["ctx_session_london"].iloc[10]) is True  # 10:00 UTC
    assert bool(result["ctx_session_new_york"].iloc[15]) is True  # 15:00 UTC


def test_minutes_since_and_until_a_macro_event():
    trigger = _frame(100)
    event_ts = trigger.index[50].to_pydatetime()
    result = context_features(trigger, macro_events=[event_ts])

    # Before the (only) event: no PAST event exists yet, so "since" is
    # NaN, while "until" counts down to it.
    assert pd.isna(result["ctx_minutes_since_macro_event"].iloc[49])
    assert result["ctx_minutes_until_macro_event"].iloc[49] == pytest.approx(5.0)

    assert result["ctx_minutes_since_macro_event"].iloc[50] == pytest.approx(0.0)
    assert result["ctx_minutes_until_macro_event"].iloc[50] == pytest.approx(0.0)

    # After it: "since" counts up, and "until" is NaN (no later event).
    assert result["ctx_minutes_since_macro_event"].iloc[55] == pytest.approx(25.0)
    assert pd.isna(result["ctx_minutes_until_macro_event"].iloc[55])


def test_no_macro_events_gives_all_nan():
    trigger = _frame(50)
    result = context_features(trigger, macro_events=[])
    assert result["ctx_minutes_since_macro_event"].isna().all()
    assert result["ctx_minutes_until_macro_event"].isna().all()


def test_spread_is_passed_through_when_given():
    trigger = _frame(10)
    spread = pd.Series(0.75, index=trigger.index)
    result = context_features(trigger, observed_spread=spread)
    assert (result["ctx_spread"] == 0.75).all()


def test_other_instrument_return_only_uses_its_own_closed_bars():
    trigger = _frame(50)
    other_close = pd.Series(
        [1000.0 + i for i in range(len(trigger.index))], index=trigger.index
    )
    n_bars = 12
    result = context_features(
        trigger, other_instrument_close=other_close, other_instrument_return_bars=n_bars,
    )

    i = 20
    # At bar i, only other_close up to and including bar i-1 has
    # actually closed -- the return must be computed from
    # other_close[i-1] and other_close[i-1-n_bars], never other_close[i]
    # itself (which has not closed yet at trigger's own bar i).
    expected = (other_close.iloc[i - 1] - other_close.iloc[i - 1 - n_bars]) / other_close.iloc[
        i - 1 - n_bars
    ]
    assert result["ctx_other_instrument_return"].iloc[i] == pytest.approx(expected)

    # Using the SAME-timestamp (not-yet-closed) value would give a
    # different number -- confirms the shift is actually load-bearing.
    leaked = (other_close.iloc[i] - other_close.iloc[i - n_bars]) / other_close.iloc[i - n_bars]
    assert result["ctx_other_instrument_return"].iloc[i] != pytest.approx(leaked)
