from datetime import UTC, datetime

import pandas as pd

from pulse.ml.features import build_feature_frame

DAY1 = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)


def _ohlc(n: int, freq: str, price: float = 2000.0) -> pd.DataFrame:
    idx = pd.date_range(DAY1, periods=n, freq=freq, tz=UTC)
    base = [price + 0.05 * i for i in range(n)]
    high = pd.Series(base, index=idx)
    low = high - 1.0
    close = high - 0.5
    return pd.DataFrame({"open": close, "high": high, "low": low, "close": close})


def test_assembles_columns_from_every_group_with_no_collisions():
    trigger = _ohlc(300, "5min")
    h1 = _ohlc(30, "1h")
    result = build_feature_frame(trigger, timeframe_ohlc={"m5": trigger, "h1": h1})

    assert len(result) == len(trigger)
    assert (result.index == trigger.index).all()
    assert "candle_doji" in result.columns
    assert "pattern_range" in result.columns
    assert "structure_higher_high" in result.columns
    assert "ctx_hour_utc" in result.columns
    assert "m5_ema_20" in result.columns
    assert "h1_ema_20" in result.columns
    assert len(result.columns) == len(set(result.columns))  # no duplicate/colliding names


def test_a_missing_timeframe_is_simply_skipped_not_filled_with_nan_columns():
    trigger = _ohlc(100, "5min")
    result = build_feature_frame(trigger, timeframe_ohlc={"m5": trigger})
    assert not any(col.startswith("h1_") for col in result.columns)
    assert not any(col.startswith("d1_") for col in result.columns)


def test_accepts_the_optional_context_inputs_without_error():
    trigger = _ohlc(100, "5min")
    macro_events = [trigger.index[50].to_pydatetime()]
    spread = pd.Series(0.75, index=trigger.index)
    other = pd.Series(28000.0, index=trigger.index)
    result = build_feature_frame(
        trigger, timeframe_ohlc={"m5": trigger}, macro_events=macro_events,
        observed_spread=spread, other_instrument_close=other,
    )
    assert "ctx_spread" in result.columns
    assert "ctx_other_instrument_return" in result.columns
    assert "ctx_minutes_since_macro_event" in result.columns
