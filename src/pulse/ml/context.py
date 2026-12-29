"""Context features: hour, session, volatility, regime, spread, time
before/after a macro announcement, movement of the other instruments. Every
one of these is a FEATURE for the model to learn from, not a Risk Engine
gate: a macro-blackout candidate, say, is still labeled normally
(`pulse.ml.labels`) -- the model gets to learn whether proximity to an
announcement matters, rather than that information being hidden by
exclusion.
"""

from datetime import datetime

import pandas as pd

from pulse.strategy import indicators

ADX_PERIOD = 14
REGIME_ADX_THRESHOLD = 20.0
VOLATILITY_LOOKBACK_BARS = 500

# Same Asian-session window already established and used for
# hyp_asian_range_mean_reversion (pulse.strategy.hypotheses) -- Tokyo
# observes no DST, so a fixed UTC window is accurate here.
ASIAN_SESSION_START_UTC_HOUR = 0
ASIAN_SESSION_END_UTC_HOUR = 7
# London and New York do observe DST; these are UTC-hour approximations
# of their real local trading hours (08:00-16:30 Europe/London,
# 09:30-16:00 America/New_York) deliberately NOT DST-corrected -- a
# reasonable first pass for a context feature (the model can still use
# it as a noisy proxy), unlike pulse.strategy.hypotheses's own London/
# NY open-momentum windows, which MUST be DST-exact since they gate an
# actual pre-registered hypothesis's entry/exit, not just a feature.
LONDON_SESSION_START_UTC_HOUR = 8
LONDON_SESSION_END_UTC_HOUR = 16
NEW_YORK_SESSION_START_UTC_HOUR = 14
NEW_YORK_SESSION_END_UTC_HOUR = 21


def _minutes_since_and_until(
    index: pd.DatetimeIndex, macro_events: list[datetime]
) -> tuple[pd.Series, pd.Series]:
    if not macro_events:
        nan = pd.Series(float("nan"), index=index)
        return nan, nan

    events = sorted(macro_events)
    events_index = pd.DatetimeIndex(events)
    since = pd.Series(float("nan"), index=index)
    until = pd.Series(float("nan"), index=index)

    pos_after = events_index.searchsorted(index, side="right")
    pos_before = events_index.searchsorted(index, side="left")
    for i, ts in enumerate(index):
        if pos_after[i] > 0:
            since.iloc[i] = (ts - events_index[pos_after[i] - 1]).total_seconds() / 60.0
        if pos_before[i] < len(events_index):
            until.iloc[i] = (events_index[pos_before[i]] - ts).total_seconds() / 60.0
    return since, until


def context_features(
    trigger: pd.DataFrame,
    *,
    macro_events: list[datetime] | None = None,
    observed_spread: pd.Series | None = None,
    other_instrument_close: pd.Series | None = None,
    other_instrument_return_bars: int = 12,
    adx_period: int = ADX_PERIOD,
) -> pd.DataFrame:
    """One row per bar in `trigger`."""
    idx = trigger.index
    hour_utc = idx.hour
    day_of_week = idx.day_of_week

    adx_frame = indicators.adx(trigger["high"], trigger["low"], trigger["close"], adx_period)
    regime_trend = (adx_frame["adx"] >= REGIME_ADX_THRESHOLD).fillna(False)

    atr = indicators.atr(trigger["high"], trigger["low"], trigger["close"], adx_period)
    volatility_percentile = atr.rolling(VOLATILITY_LOOKBACK_BARS, min_periods=20).rank(pct=True)

    since, until = _minutes_since_and_until(idx, macro_events or [])

    data = {
        "ctx_hour_utc": hour_utc,
        "ctx_day_of_week": day_of_week,
        "ctx_session_asian": (hour_utc >= ASIAN_SESSION_START_UTC_HOUR)
        & (hour_utc < ASIAN_SESSION_END_UTC_HOUR),
        "ctx_session_london": (hour_utc >= LONDON_SESSION_START_UTC_HOUR)
        & (hour_utc < LONDON_SESSION_END_UTC_HOUR),
        "ctx_session_new_york": (hour_utc >= NEW_YORK_SESSION_START_UTC_HOUR)
        & (hour_utc < NEW_YORK_SESSION_END_UTC_HOUR),
        "ctx_atr": atr,
        "ctx_volatility_percentile": volatility_percentile,
        "ctx_regime_trend": regime_trend,
        "ctx_minutes_since_macro_event": since,
        "ctx_minutes_until_macro_event": until,
    }

    if observed_spread is not None:
        data["ctx_spread"] = observed_spread.reindex(idx)

    if other_instrument_close is not None:
        # The other instrument's own bar must have actually closed to
        # be usable -- shift(1) before the as-of reindex, same
        # discipline as pulse.strategy.signals.as_of_last_closed.
        other_closed = other_instrument_close.shift(1)
        combined_index = other_closed.index.union(idx)
        other_aligned = other_closed.reindex(combined_index).sort_index().ffill().reindex(idx)
        other_return = other_aligned.pct_change(other_instrument_return_bars)
        data["ctx_other_instrument_return"] = other_return

    return pd.DataFrame(data, index=idx)
