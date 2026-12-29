"""The three rule-based strategies: Trend Pullback, Breakout & Retest, and
Volatility Expansion. Each triggers on a lower timeframe (M5/M15) filtered
by a higher one (H1/H4).

Every strategy here is a plain, deterministic rule -- same input bars,
same signals, every time. The exact thresholds below are
a reasonable first pass, not a tuned or validated choice; nothing in
this module draws a performance conclusion, it only emits candidates for
`labeling.py` and `backtest.py` to score.

Inputs are plain OHLC frames (columns `open`, `high`, `low`, `close`,
float) -- a trading-cost-free "mid" view of the market. Where the real
bid/ask spread matters is the cost model (`costs.py`), not here.
"""

from dataclasses import dataclass
from typing import Literal

import pandas as pd

from pulse.strategy import indicators
from pulse.strategy.costs import Direction

Strategy = Literal["trend_pullback", "breakout_retest", "volatility_expansion"]


@dataclass(frozen=True)
class CandidateSignal:
    ts: pd.Timestamp
    strategy: Strategy
    direction: Direction
    entry_price: float
    stop_distance: float  # 1R, in price units -- from ATR at signal time
    reason: str


def _mid(bid: pd.Series, ask: pd.Series) -> pd.Series:
    """Average of bid/ask where both exist; falls back to bid alone
    where ask wasn't observed (a bid-only histdata.com CSV bar, see
    `csv_importer.py`) rather than propagating NaN -- the spread itself
    is handled separately and explicitly by the cost model
    (`costs.effective_spread`), never guessed at here.
    """
    return ((bid + ask) / 2.0).where(ask.notna(), bid)


def mid_ohlc(open_bid, high_bid, low_bid, close_bid, open_ask, high_ask, low_ask, close_ask):
    """A costs-free "mid" OHLC frame: where the market is, as opposed to
    what it costs to trade it (that's `costs.py`'s job)."""
    return pd.DataFrame(
        {
            "open": _mid(open_bid, open_ask),
            "high": _mid(high_bid, high_ask),
            "low": _mid(low_bid, low_ask),
            "close": _mid(close_bid, close_ask),
        }
    )


def as_of_last_closed(filter_series: pd.Series, target_index: pd.DatetimeIndex) -> pd.Series:
    """Re-index a higher-timeframe value onto `target_index`, exposing
    only the last *fully closed* higher-timeframe bar at each target
    timestamp.

    Higher-timeframe bars are labeled by their open time (left-closed,
    same convention as `aggregate.py`), so a bar's own value is only
    known once the *next* bar of that timeframe opens -- hence the
    `shift(1)` before the as-of join. Using the unshifted value would
    leak that bar's own still-in-progress close into signals computed
    before it actually closed.
    """
    shifted = filter_series.shift(1)
    combined_index = shifted.index.union(target_index)
    return shifted.reindex(combined_index).sort_index().ffill().reindex(target_index)


def generate_trend_pullback_signals(
    trigger: pd.DataFrame,
    filter_: pd.DataFrame,
    *,
    ema_fast: int = 20,
    ema_mid: int = 50,
    ema_slow: int = 200,
    rsi_period: int = 14,
    atr_period: int = 14,
    pullback_lookback: int = 5,
    rsi_pullback_threshold: float = 50.0,
) -> list[CandidateSignal]:
    """H1/H4 trend filter (EMA20/50/200 stacked) + M5/M15 pullback-and-
    resume trigger: price dips to/through the fast EMA against the trend
    then closes back beyond it with RSI turning back in the trend's favor.
    """
    f_ema_fast = indicators.ema(filter_["close"], ema_fast)
    f_ema_mid = indicators.ema(filter_["close"], ema_mid)
    f_ema_slow = indicators.ema(filter_["close"], ema_slow)
    uptrend = as_of_last_closed(
        (f_ema_fast > f_ema_mid) & (f_ema_mid > f_ema_slow), trigger.index
    ).fillna(False)
    downtrend = as_of_last_closed(
        (f_ema_fast < f_ema_mid) & (f_ema_mid < f_ema_slow), trigger.index
    ).fillna(False)

    t_ema_fast = indicators.ema(trigger["close"], ema_fast)
    t_rsi = indicators.rsi(trigger["close"], rsi_period)
    t_atr = indicators.atr(trigger["high"], trigger["low"], trigger["close"], atr_period)

    recent_dip_below = (trigger["low"] <= t_ema_fast).rolling(pullback_lookback).max() == 1
    recent_dip_above = (trigger["high"] >= t_ema_fast).rolling(pullback_lookback).max() == 1

    long_trigger = (
        uptrend
        & recent_dip_below
        & (trigger["close"] > t_ema_fast)
        & (t_rsi > rsi_pullback_threshold)
    )
    short_trigger = (
        downtrend
        & recent_dip_above
        & (trigger["close"] < t_ema_fast)
        & (t_rsi < (100.0 - rsi_pullback_threshold))
    )

    signals: list[CandidateSignal] = []
    for ts in trigger.index[long_trigger.fillna(False)]:
        stop = t_atr.loc[ts]
        if pd.notna(stop) and stop > 0:
            signals.append(
                CandidateSignal(
                    ts,
                    "trend_pullback",
                    "long",
                    trigger.loc[ts, "close"],
                    float(stop),
                    "H1 uptrend, M5 pullback to EMA then resumed",
                )
            )
    for ts in trigger.index[short_trigger.fillna(False)]:
        stop = t_atr.loc[ts]
        if pd.notna(stop) and stop > 0:
            signals.append(
                CandidateSignal(
                    ts,
                    "trend_pullback",
                    "short",
                    trigger.loc[ts, "close"],
                    float(stop),
                    "H1 downtrend, M5 pullback to EMA then resumed",
                )
            )
    return sorted(signals, key=lambda s: s.ts)


def generate_breakout_retest_signals(
    trigger: pd.DataFrame,
    filter_: pd.DataFrame,
    *,
    donchian_period: int = 20,
    atr_period: int = 14,
    adx_period: int = 14,
    adx_threshold: float = 20.0,
    retest_window: int = 5,
    retest_tolerance_atr: float = 0.5,
) -> list[CandidateSignal]:
    """H1/H4 ADX filter (the market isn't dead quiet) + M5/M15 Donchian
    breakout followed by a retest of the broken level holding.
    """
    f_adx = indicators.adx(filter_["high"], filter_["low"], filter_["close"], adx_period)["adx"]
    active = as_of_last_closed(f_adx > adx_threshold, trigger.index).fillna(False)

    channel = indicators.donchian(trigger["high"], trigger["low"], donchian_period)
    t_atr = indicators.atr(trigger["high"], trigger["low"], trigger["close"], atr_period)

    breakout_up = trigger["close"] > channel["upper"]
    breakout_down = trigger["close"] < channel["lower"]

    signals: list[CandidateSignal] = []
    n = len(trigger)
    breakout_up_idx = [i for i in range(n) if bool(breakout_up.iloc[i])]
    breakout_down_idx = [i for i in range(n) if bool(breakout_down.iloc[i])]

    for start in breakout_up_idx:
        level = channel["upper"].iloc[start]
        if pd.isna(level):
            continue
        atr_at_breakout = t_atr.iloc[start]
        if pd.isna(atr_at_breakout) or atr_at_breakout <= 0:
            continue
        for j in range(start + 1, min(start + 1 + retest_window, n)):
            if not active.iloc[j]:
                continue
            retested = trigger["low"].iloc[j] <= level + retest_tolerance_atr * atr_at_breakout
            confirmed = trigger["close"].iloc[j] > level
            if retested and confirmed:
                signals.append(
                    CandidateSignal(
                        trigger.index[j],
                        "breakout_retest",
                        "long",
                        float(trigger["close"].iloc[j]),
                        float(t_atr.iloc[j]),
                        "Donchian breakout up, retest held",
                    )
                )
                break

    for start in breakout_down_idx:
        level = channel["lower"].iloc[start]
        if pd.isna(level):
            continue
        atr_at_breakout = t_atr.iloc[start]
        if pd.isna(atr_at_breakout) or atr_at_breakout <= 0:
            continue
        for j in range(start + 1, min(start + 1 + retest_window, n)):
            if not active.iloc[j]:
                continue
            retested = trigger["high"].iloc[j] >= level - retest_tolerance_atr * atr_at_breakout
            confirmed = trigger["close"].iloc[j] < level
            if retested and confirmed:
                signals.append(
                    CandidateSignal(
                        trigger.index[j],
                        "breakout_retest",
                        "short",
                        float(trigger["close"].iloc[j]),
                        float(t_atr.iloc[j]),
                        "Donchian breakout down, retest held",
                    )
                )
                break

    return sorted(signals, key=lambda s: s.ts)


def generate_volatility_expansion_signals(
    trigger: pd.DataFrame,
    filter_: pd.DataFrame,
    *,
    bollinger_period: int = 20,
    atr_period: int = 14,
    squeeze_lookback: int = 20,
    expansion_multiplier: float = 1.5,
) -> list[CandidateSignal]:
    """M5/M15 volatility-squeeze-then-expansion trigger: Bollinger
    bandwidth at a local low, followed by a true-range bar well beyond
    the prevailing ATR, traded in the expansion bar's own direction.

    `filter_` (H1/H4) is accepted for interface symmetry with the other
    two strategies and reserved for a future regime filter; it is not
    used yet.
    """
    del filter_

    bands = indicators.bollinger(trigger["close"], bollinger_period)
    bandwidth = (bands["upper"] - bands["lower"]) / bands["mid"]
    t_atr = indicators.atr(trigger["high"], trigger["low"], trigger["close"], atr_period)
    t_tr = indicators.true_range(trigger["high"], trigger["low"], trigger["close"])

    # Strictly causal: today's squeeze reading only looks at bars *before*
    # today, so "was it squeezed" never includes today's own expansion.
    was_squeezed = bandwidth.shift(1) <= bandwidth.shift(1).rolling(squeeze_lookback).min()
    expanded = t_tr > expansion_multiplier * t_atr.shift(1)

    trigger_mask = (was_squeezed & expanded).fillna(False)

    signals: list[CandidateSignal] = []
    for ts in trigger.index[trigger_mask]:
        stop = t_atr.loc[ts]
        if pd.isna(stop) or stop <= 0:
            continue
        close_above_open = trigger.loc[ts, "close"] > trigger.loc[ts, "open"]
        direction: Direction = "long" if close_above_open else "short"
        signals.append(
            CandidateSignal(
                ts,
                "volatility_expansion",
                direction,
                float(trigger.loc[ts, "close"]),
                float(stop),
                "Bollinger squeeze followed by a true-range expansion",
            )
        )
    return signals
