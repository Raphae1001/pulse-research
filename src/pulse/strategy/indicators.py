"""Technical indicators used by the strategies.

Every function here is causal: the value at index `t` only ever depends on
bars at or before `t`. That's what makes them safe to use as point-in-time
features -- a signal computed at bar `t` never sees bar `t+1`. `donchian`
is the one exception worth calling out explicitly: its channel is shifted
back one bar on purpose, because a channel that includes the current bar's
own high/low can never be "broken" by that same bar.

Inputs/outputs are plain floats (via pandas/numpy) -- these are derived
statistics, not money, so `Decimal` doesn't apply here the way it does to
prices and P&L elsewhere in PULSE.
"""

import numpy as np
import pandas as pd


def ema(close: pd.Series, span: int) -> pd.Series:
    return close.ewm(span=span, adjust=False).mean()


def macd(
    close: pd.Series, *, fast: int = 12, slow: int = 26, signal: int = 9
) -> pd.DataFrame:
    """Standard MACD: fast EMA minus slow EMA, its own signal-line EMA,
    and the histogram (macd - signal)."""
    macd_line = ema(close, fast) - ema(close, slow)
    signal_line = ema(macd_line, signal)
    return pd.DataFrame(
        {"macd": macd_line, "signal": signal_line, "histogram": macd_line - signal_line}
    )


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder's RSI."""
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    out = 100.0 - (100.0 / (1.0 + rs))
    return out.where(avg_loss != 0.0, 100.0)


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    prev_close = close.shift(1)
    return pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(
        axis=1
    )


def atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder's ATR (the standard choice for trading stop distances)."""
    tr = true_range(high, low, close)
    return tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def adx(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.DataFrame:
    """Wilder's ADX, alongside the +DI/-DI it's derived from."""
    up_move = high.diff()
    down_move = -low.diff()

    plus_dm = up_move.where((up_move > down_move) & (up_move > 0.0), 0.0)
    minus_dm = down_move.where((down_move > up_move) & (down_move > 0.0), 0.0)

    tr = true_range(high, low, close)
    smoothed_tr = tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    smoothed_plus_dm = plus_dm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    smoothed_minus_dm = minus_dm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()

    plus_di = 100.0 * smoothed_plus_dm / smoothed_tr.replace(0.0, np.nan)
    minus_di = 100.0 * smoothed_minus_dm / smoothed_tr.replace(0.0, np.nan)

    di_sum = (plus_di + minus_di).replace(0.0, np.nan)
    dx = 100.0 * (plus_di - minus_di).abs() / di_sum
    adx_value = dx.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()

    return pd.DataFrame({"plus_di": plus_di, "minus_di": minus_di, "adx": adx_value})


def bollinger(close: pd.Series, period: int = 20, num_std: float = 2.0) -> pd.DataFrame:
    mid = close.rolling(period, min_periods=period).mean()
    std = close.rolling(period, min_periods=period).std(ddof=0)
    return pd.DataFrame({"mid": mid, "upper": mid + num_std * std, "lower": mid - num_std * std})


def donchian(high: pd.Series, low: pd.Series, period: int = 20) -> pd.DataFrame:
    """Channel over the `period` bars *before* the current one.

    Shifted back one bar deliberately: a channel that includes bar `t`'s
    own high/low is never broken by bar `t` itself, which would make a
    breakout-on-this-channel strategy triggerable only on bar `t+1` at the
    earliest and silently off-by-one. Shifting makes "does this bar close
    outside the channel" the exact, intended breakout test.
    """
    upper = high.rolling(period, min_periods=period).max().shift(1)
    lower = low.rolling(period, min_periods=period).min().shift(1)
    return pd.DataFrame({"upper": upper, "lower": lower})


def _session_key(index: pd.DatetimeIndex) -> pd.Series:
    """UTC calendar day as the trading "session" -- not a market-hours
    session, just a simple, documented boundary consistent with the rest
    of PULSE's UTC-day-aligned aggregation. Revisit if a real session
    definition (e.g. a specific market's open-to-open) is ever supplied.
    """
    return pd.Series(index.date, index=index)


def vwap_session(high: pd.Series, low: pd.Series, close: pd.Series, volume: pd.Series) -> pd.Series:
    """Volume-weighted average price, cumulative within each UTC day."""
    typical_price = (high + low + close) / 3.0
    session = _session_key(close.index)
    pv = (typical_price * volume).groupby(session).cumsum()
    cum_volume = volume.groupby(session).cumsum()
    return pv / cum_volume.replace(0.0, np.nan)


def session_levels(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.DataFrame:
    """Running (point-in-time) session open/high/low, plus the *prior*
    session's final high/low/close as fixed reference levels.

    `session_high`/`session_low` are expanding max/min within the current
    session -- at any bar they reflect only the session so far, never the
    eventual full-session extreme. `prior_session_*` are safe to use as a
    fixed value throughout the whole current session because they come
    from a session that has already fully closed.
    """
    session = _session_key(close.index)
    grouped_high = high.groupby(session)
    grouped_low = low.groupby(session)

    session_open = close.groupby(session).transform("first")
    session_high = grouped_high.cummax()
    session_low = grouped_low.cummin()

    daily_high = grouped_high.max()
    daily_low = grouped_low.min()
    daily_close = close.groupby(session).last()

    prior_high = session.map(daily_high.shift(1))
    prior_low = session.map(daily_low.shift(1))
    prior_close = session.map(daily_close.shift(1))

    return pd.DataFrame(
        {
            "session_open": session_open,
            "session_high": session_high,
            "session_low": session_low,
            "prior_session_high": prior_high,
            "prior_session_low": prior_low,
            "prior_session_close": prior_close,
        },
        index=close.index,
    )
