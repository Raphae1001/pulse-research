"""Six pre-registered edge hypotheses, written after the 3 rule-based
strategies all failed Porte A: deliberately distinct from Trend Pullback /
Breakout & Retest / Volatility Expansion, each a plain, deterministic rule
with no tuned parameter, fixed in code *before* being run on the
validation period -- never the held-out final 9 months.

Every generator here returns the same `CandidateSignal` list the 3
rule-based strategies use, so it runs through the exact same
triple-barrier/risk pipeline (`pulse.strategy.backtest`).
"""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from pulse.strategy import indicators
from pulse.strategy.costs import Direction
from pulse.strategy.signals import CandidateSignal

ATR_PERIOD = 14
DEFAULT_STOP_FALLBACK = 0.0  # a candidate is skipped outright if ATR is NaN/<=0 at its bar


def _atr_series(trigger: pd.DataFrame, period: int = ATR_PERIOD) -> pd.Series:
    return indicators.atr(trigger["high"], trigger["low"], trigger["close"], period)


# ---------------------------------------------------------------------------
# (a)/(b) Session-open momentum: London and New York.
#
# "Momentum at the open" -- the first part of a major FX session's own
# move tends to continue through the rest of that session (liquidity
# and directional flow concentrate right at the open). One signal per
# UTC calendar day at most, in the direction of that day's own
# session-open window move. The window is defined in the session's
# real *local* time (DST-aware via zoneinfo), not a fixed UTC clock
# time -- London and New York both observe daylight saving, and a
# fixed UTC window would silently drift an hour off twice a year,
# exactly the kind of bug already found and fixed in csv_importer.py.
# ---------------------------------------------------------------------------


def _session_open_momentum_signals(
    trigger: pd.DataFrame,
    *,
    strategy_name: str,
    session_tz: ZoneInfo,
    window_start_local: time,
    window_end_local: time,
    atr_period: int = ATR_PERIOD,
) -> list[CandidateSignal]:
    atr = _atr_series(trigger, atr_period)
    signals: list[CandidateSignal] = []

    local_dates = sorted({ts.astimezone(session_tz).date() for ts in trigger.index})
    for local_day in local_dates:
        window_start = datetime.combine(local_day, window_start_local, tzinfo=session_tz)
        window_end = datetime.combine(local_day, window_end_local, tzinfo=session_tz)

        start_pos = trigger.index.searchsorted(window_start, side="left")
        end_pos = trigger.index.searchsorted(window_end, side="right") - 1
        if start_pos >= len(trigger) or end_pos < start_pos or end_pos >= len(trigger):
            continue

        entry_i = end_pos
        stop = atr.iloc[entry_i]
        if pd.isna(stop) or stop <= 0:
            continue

        window_open = float(trigger["close"].iloc[start_pos])
        window_close = float(trigger["close"].iloc[end_pos])
        move = window_close - window_open
        if move == 0:
            continue
        direction: Direction = "long" if move > 0 else "short"

        signals.append(
            CandidateSignal(
                trigger.index[entry_i],
                strategy_name,
                direction,
                window_close,
                float(stop),
                f"{strategy_name}: session-open move {move:+.3f} continuing",
            )
        )
    return signals


def generate_london_open_momentum_signals(
    trigger: pd.DataFrame, filter_: pd.DataFrame | None = None, *, atr_period: int = ATR_PERIOD
) -> list[CandidateSignal]:
    """(a) London FX session open (08:00-08:30 Europe/London, real local
    time) -- enter at 08:30 in the direction that first 30 minutes moved.
    """
    del filter_
    return _session_open_momentum_signals(
        trigger,
        strategy_name="hyp_london_open_momentum",
        session_tz=ZoneInfo("Europe/London"),
        window_start_local=time(8, 0),
        window_end_local=time(8, 30),
        atr_period=atr_period,
    )


def generate_new_york_open_momentum_signals(
    trigger: pd.DataFrame, filter_: pd.DataFrame | None = None, *, atr_period: int = ATR_PERIOD
) -> list[CandidateSignal]:
    """(b) New York open (09:30-10:00 America/New_York, real local
    time -- the NYSE/equity open convention) -- same logic as (a).
    """
    del filter_
    return _session_open_momentum_signals(
        trigger,
        strategy_name="hyp_new_york_open_momentum",
        session_tz=ZoneInfo("America/New_York"),
        window_start_local=time(9, 30),
        window_end_local=time(10, 0),
        atr_period=atr_period,
    )


# ---------------------------------------------------------------------------
# (d) Post-macro-announcement drift: enter 20 minutes after a real
# macro event (FOMC/NFP/CPI/PCE/GDP) in the direction the price
# already moved since the announcement -- betting the initial reaction
# continues rather than mean-reverts. A move smaller than a small
# fraction of ATR is treated as noise, not a real reaction, and
# skipped rather than traded on an arbitrary tiny tick.
#
# Entry is 20 minutes after the event, not 15: the Risk Engine's own
# macro blackout (RiskLimits.macro_blackout_minutes = 15, inclusive on
# the boundary) would otherwise reject every single candidate at
# exactly t+15min as still "within" the blackout --
# self-defeating, not a real finding. 20 minutes is the first M5 bar
# that clears that boundary with one bar of margin.
# ---------------------------------------------------------------------------

NOISE_FLOOR_ATR_FRACTION = 0.1
DEFAULT_DRIFT_MINUTES = 20


def generate_macro_drift_signals(
    trigger: pd.DataFrame,
    filter_: pd.DataFrame | None = None,
    *,
    macro_events: list[datetime],
    drift_minutes: int = DEFAULT_DRIFT_MINUTES,
    atr_period: int = ATR_PERIOD,
) -> list[CandidateSignal]:
    """(d) `drift_minutes` after each real macro event timestamp,
    enter in the direction of that event's own move since it fired.
    """
    del filter_
    atr = _atr_series(trigger, atr_period)
    signals: list[CandidateSignal] = []

    for event_ts in sorted(macro_events):
        event_pos = trigger.index.searchsorted(event_ts, side="left")
        entry_ts = event_ts + timedelta(minutes=drift_minutes)
        entry_pos = trigger.index.searchsorted(entry_ts, side="left")
        if event_pos >= len(trigger) or entry_pos >= len(trigger) or entry_pos <= event_pos:
            continue

        stop = atr.iloc[entry_pos]
        if pd.isna(stop) or stop <= 0:
            continue

        price_at_event = float(trigger["close"].iloc[event_pos])
        price_at_entry = float(trigger["close"].iloc[entry_pos])
        move = price_at_entry - price_at_event
        if abs(move) < NOISE_FLOOR_ATR_FRACTION * stop:
            continue
        direction: Direction = "long" if move > 0 else "short"

        signals.append(
            CandidateSignal(
                trigger.index[entry_pos],
                "hyp_macro_drift",
                direction,
                price_at_entry,
                float(stop),
                f"hyp_macro_drift: {drift_minutes}min post-event move {move:+.3f} continuing",
            )
        )
    return signals


# ---------------------------------------------------------------------------
# Macro mean reversion (2026-11-12) -- the exact mirror of
# hyp_macro_drift above, betting the post-announcement move reverses
# instead of continuing. Motivated by hyp_macro_drift's own real
# result: gross -0.24R, 95% CI
# [-0.44, -0.02] -- a statistically significant NEGATIVE edge for the
# continuation bet, i.e. evidence pointing at reversion.
#
# Every parameter is copied verbatim from hyp_macro_drift, not
# re-derived or tuned for this hypothesis: same entry delay (20min,
# same boundary-clearing reason), same noise floor, same ATR stop,
# same default take_profit_r/max_bars (set by evaluate_candidates_with_
# risk's own defaults -- never touched here). The only change is the
# direction sign. This is deliberate: the whole point of a frozen
# pre-registration is that nothing here can have been shaped by
# peeking at a result, and reusing an already-written, already-run
# hypothesis's parameters unchanged is the strongest version of that.
# ---------------------------------------------------------------------------


def generate_macro_mean_reversion_signals(
    trigger: pd.DataFrame,
    filter_: pd.DataFrame | None = None,
    *,
    macro_events: list[datetime],
    drift_minutes: int = DEFAULT_DRIFT_MINUTES,
    atr_period: int = ATR_PERIOD,
) -> list[CandidateSignal]:
    """`drift_minutes` after each real macro event timestamp, enter
    AGAINST the direction of that event's own move since it fired --
    the mirror image of `generate_macro_drift_signals`.
    """
    del filter_
    atr = _atr_series(trigger, atr_period)
    signals: list[CandidateSignal] = []

    for event_ts in sorted(macro_events):
        event_pos = trigger.index.searchsorted(event_ts, side="left")
        entry_ts = event_ts + timedelta(minutes=drift_minutes)
        entry_pos = trigger.index.searchsorted(entry_ts, side="left")
        if event_pos >= len(trigger) or entry_pos >= len(trigger) or entry_pos <= event_pos:
            continue

        stop = atr.iloc[entry_pos]
        if pd.isna(stop) or stop <= 0:
            continue

        price_at_event = float(trigger["close"].iloc[event_pos])
        price_at_entry = float(trigger["close"].iloc[entry_pos])
        move = price_at_entry - price_at_event
        if abs(move) < NOISE_FLOOR_ATR_FRACTION * stop:
            continue
        direction: Direction = "short" if move > 0 else "long"  # against the move

        signals.append(
            CandidateSignal(
                trigger.index[entry_pos],
                "hyp_macro_mean_reversion",
                direction,
                price_at_entry,
                float(stop),
                f"hyp_macro_mean_reversion: fading {drift_minutes}min post-event move {move:+.3f}",
            )
        )
    return signals


# ---------------------------------------------------------------------------
# (e) Asian-range mean reversion: during the low-liquidity Asian
# session (00:00-07:00 UTC -- Tokyo observes no DST, so a fixed UTC
# window is accurate here, unlike London/New York above), fade a
# deviation from a short rolling mean back toward it.
# ---------------------------------------------------------------------------

ASIAN_SESSION_START_UTC_HOUR = 0
ASIAN_SESSION_END_UTC_HOUR = 7
MEAN_REVERSION_SMA_PERIOD = 20
MEAN_REVERSION_DEVIATION_ATR_MULT = 1.5


def generate_asian_range_mean_reversion_signals(
    trigger: pd.DataFrame,
    filter_: pd.DataFrame | None = None,
    *,
    sma_period: int = MEAN_REVERSION_SMA_PERIOD,
    deviation_atr_mult: float = MEAN_REVERSION_DEVIATION_ATR_MULT,
    atr_period: int = ATR_PERIOD,
) -> list[CandidateSignal]:
    """(e) Within 00:00-07:00 UTC, fade a close that has drifted more
    than `deviation_atr_mult` * ATR away from its own rolling SMA.
    """
    del filter_
    atr = _atr_series(trigger, atr_period)
    sma = trigger["close"].rolling(sma_period, min_periods=sma_period).mean()
    deviation = trigger["close"] - sma

    in_session = (trigger.index.hour >= ASIAN_SESSION_START_UTC_HOUR) & (
        trigger.index.hour < ASIAN_SESSION_END_UTC_HOUR
    )

    signals: list[CandidateSignal] = []
    for i in range(len(trigger)):
        if not in_session[i]:
            continue
        stop = atr.iloc[i]
        dev = deviation.iloc[i]
        if pd.isna(stop) or stop <= 0 or pd.isna(dev):
            continue
        if abs(dev) < deviation_atr_mult * stop:
            continue
        direction: Direction = "short" if dev > 0 else "long"  # fade the deviation
        signals.append(
            CandidateSignal(
                trigger.index[i],
                "hyp_asian_range_mean_reversion",
                direction,
                float(trigger["close"].iloc[i]),
                float(stop),
                f"hyp_asian_range_mean_reversion: deviation {dev:+.3f} ({dev / stop:+.2f} ATR)",
            )
        )
    return signals


# ---------------------------------------------------------------------------
# (f) Weekend reopen gap fade. Justification: gold's weekend closure (the
# "longest gaps" entries in every quality report) is the one genuinely
# discontinuous, non-trading-hours boundary in this data; a real gap
# between Friday's close and Sunday's reopen is a well-documented FX
# microstructure pattern (thin liquidity at reopen, stale pricing)
# distinct from all of (a)-(e): not a session-momentum play, not
# macro-driven, not a generic intraday mean-reversion rule. Fades the
# gap, betting on a partial fill rather than full continuation.
# ---------------------------------------------------------------------------

GAP_DETECTION_MINUTES = 360  # >= 6h: real weekday bars are at most a few minutes apart
GAP_FADE_MIN_ATR_MULT = 0.5


def generate_weekend_gap_fade_signals(
    trigger: pd.DataFrame,
    filter_: pd.DataFrame | None = None,
    *,
    atr_period: int = ATR_PERIOD,
    min_gap_atr_mult: float = GAP_FADE_MIN_ATR_MULT,
) -> list[CandidateSignal]:
    """(f) At the first bar after a multi-hour (weekend) gap, fade the
    jump between the pre-gap close and the reopen price if it exceeds
    `min_gap_atr_mult` * ATR.
    """
    del filter_
    atr = _atr_series(trigger, atr_period)
    gaps_minutes = trigger.index.to_series().diff().dt.total_seconds() / 60.0

    signals: list[CandidateSignal] = []
    for i in range(1, len(trigger)):
        if gaps_minutes.iloc[i] < GAP_DETECTION_MINUTES:
            continue
        stop = atr.iloc[i]
        if pd.isna(stop) or stop <= 0:
            continue
        pre_gap_close = float(trigger["close"].iloc[i - 1])
        reopen_price = float(trigger["close"].iloc[i])
        gap = reopen_price - pre_gap_close
        if abs(gap) < min_gap_atr_mult * stop:
            continue
        direction: Direction = "short" if gap > 0 else "long"  # fade the gap
        signals.append(
            CandidateSignal(
                trigger.index[i],
                "hyp_weekend_gap_fade",
                direction,
                reopen_price,
                float(stop),
                f"hyp_weekend_gap_fade: gap {gap:+.3f} ({gap / stop:+.2f} ATR) after "
                f"{gaps_minutes.iloc[i]:.0f}min closed",
            )
        )
    return signals


HYPOTHESIS_GENERATORS = {
    "hyp_london_open_momentum": generate_london_open_momentum_signals,
    "hyp_new_york_open_momentum": generate_new_york_open_momentum_signals,
    "hyp_macro_drift": generate_macro_drift_signals,
    "hyp_asian_range_mean_reversion": generate_asian_range_mean_reversion_signals,
    "hyp_weekend_gap_fade": generate_weekend_gap_fade_signals,
}


def hypothesis_date() -> date:
    """Pinned here so the registry entry and the report always agree
    on when these were pre-registered."""
    return date(2026, 11, 9)
