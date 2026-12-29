"""Live signal generation, risk gating, and paper tracking -- one poll
cycle at a time. XAUUSD and NSXUSD, M5 trigger / H1 filter (the same
convention the real backtest uses, see `pulse.strategy.cli`), run through
the 3 rule-based strategies plus the pre-registered
`hyp_macro_mean_reversion` hypothesis. Every new candidate is risk-gated
with the SAME constraints and order as
`pulse.strategy.backtest.evaluate_candidates_with_risk` -- just reading
that running state from the `trades` table (`pulse.live.risk_state`)
instead of an in-memory loop over a known candidate list -- and then
paper-tracked to its real outcome whether or not the Risk Engine accepted
it.

NSXUSD has no contract spec yet (the broker config, `pulse.broker_config`,
only describes XAUUSD's own contract), so it runs
`capital_independent=True` -- the same gap and the same fix already used
for it in the one-shot macro test
(`pulse.strategy.cli.run_macro_mean_reversion_once`). Every other Risk
Engine constraint still applies; only real position sizing and the
capital-relative daily loss lock are skipped.
"""

import logging
import math
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Literal

import httpx
import pandas as pd
from sqlalchemy.orm import Session

from pulse.broker_config import BrokerConfig
from pulse.db.models import SignalState
from pulse.live import risk_state
from pulse.live.paper import (
    confirm_pending_candidate,
    open_candidate_exists,
    open_paper_trade,
    open_pending_candidate,
    pending_candidates,
    update_open_trades_over_bars,
)
from pulse.marketdata import capital_com_importer
from pulse.marketdata.aggregate import aggregate_range
from pulse.marketdata.capital_com import CapitalComClient
from pulse.marketdata.macro_calendar import load_macro_events
from pulse.marketdata.yahoo_importer import import_m1_live
from pulse.ml.features import build_feature_frame
from pulse.ml.shadow import load_shadow_model, score_by_timestamp
from pulse.risk.limits import RiskLimits
from pulse.risk.rules import is_within_macro_blackout, is_within_trading_pause, next_forced_exit
from pulse.risk.sizing import size_position
from pulse.strategy import hypotheses, signals
from pulse.strategy.backtest import next_bar_execution_price
from pulse.strategy.cli import load_timeframe
from pulse.strategy.costs import CostModel, effective_spread
from pulse.strategy.signals import CandidateSignal
from pulse.timeutil import utcnow

log = logging.getLogger("pulse.live.engine")

TRIGGER_TF = "M5"
FILTER_TF = "H1"
BAR_MINUTES = 5
FILTER_BAR_MINUTES = 60
LOOKBACK_DAYS = 30  # enough M5/H1 history for EMA200/ADX/Donchian warmup
# Loaded in addition to M5/H1 so a shadow model's feature frame
# (pulse.ml.features.build_feature_frame) can be built live -- "H1" is
# FILTER_TF above, not repeated here.
SHADOW_EXTRA_TIMEFRAMES = ("M15", "H4", "D1")
STALE_TRADE_WINDOW = timedelta(hours=6)  # comfortably covers the longest possible paper trade
# Candidates are generated over the full LOOKBACK_DAYS window (indicators
# need that history to warm up), but only ones this recent are actually
# opened as paper trades -- otherwise the very first-ever poll, finding
# none of the last 30 days' candidates in `trades` yet, would backfill
# every one of them at once as if they were all fresh live signals.
NEW_SIGNAL_WINDOW = timedelta(hours=6)

# WAIT state when the data is more than 2 M5 bars behind -- no new
# candidates are generated while the feed is this stale (open trades
# are still managed: that's not new risk-taking). NOTE: Yahoo's GC=F/
# NQ=F feed (pulse.marketdata.yahoo_importer) was measured at ~10min
# delay (2026-11-12), i.e. right at this threshold -- with that feed,
# the live engine will spend most of its time in WAIT. This is
# correct, not a bug: it is the real reason a non-delayed feed is
# needed before live signals are practically useful.
MAX_STALE_BARS = 2

CORE_STRATEGY_GENERATORS = {
    "trend_pullback": signals.generate_trend_pullback_signals,
    "breakout_retest": signals.generate_breakout_retest_signals,
    "volatility_expansion": signals.generate_volatility_expansion_signals,
}
MACRO_MEAN_REVERSION_STRATEGY = "hyp_macro_mean_reversion"


@dataclass(frozen=True)
class LiveInstrumentConfig:
    instrument: str
    yahoo_symbol: str
    broker_config: BrokerConfig
    cost_model: CostModel
    capital_independent: bool
    tz_name: str
    # Capital.com epic (pulse.marketdata.capital_com), the primary feed
    # since 2026-11-15 -- None means this instrument has no epic
    # configured yet, so it always falls back to Yahoo. Unrelated to
    # `capital_independent` above (an older, pre-existing field about
    # position sizing, not about the Capital.com broker).
    capital_epic: str | None = None


@dataclass(frozen=True)
class LiveSignalEvent:
    instrument: str
    strategy: str
    direction: str
    ts: pd.Timestamp
    entry_price: float
    signal_state: str
    rejection_reason: str | None


FeedState = Literal["ok", "wait"]
FeedSource = Literal["capital_com", "yahoo_fallback"]


@dataclass(frozen=True)
class LiveCycleResult:
    feed_state: FeedState
    events: list[LiveSignalEvent]
    # Which feed this cycle's bars actually came from -- "yahoo_fallback"
    # means Capital.com was unreachable, unconfigured, or this instrument
    # has no epic yet (surfaced to the user as "PAPER retardé").
    feed_source: FeedSource = "yahoo_fallback"


def is_feed_stale(latest_bar_ts, now) -> bool:
    return now - latest_bar_ts > timedelta(minutes=MAX_STALE_BARS * BAR_MINUTES)


def _trim_to_closed_bars(df: pd.DataFrame, now: pd.Timestamp, bar_minutes: int) -> pd.DataFrame:
    """Drops the still-forming last bucket (the one `now` falls inside)
    so a live poll never generates a signal, or checks a barrier,
    against a bar that hasn't actually finished yet.
    """
    if df.empty:
        return df
    epoch = pd.Timestamp("1970-01-01", tz="UTC")
    elapsed_minutes = (now - epoch).total_seconds() / 60.0
    bucket_minutes = (elapsed_minutes // bar_minutes) * bar_minutes
    current_bucket_start = epoch + timedelta(minutes=bucket_minutes)
    return df[df.index < current_bucket_start]


def _risk_gate(
    session: Session,
    candidate: CandidateSignal,
    *,
    now,
    config: LiveInstrumentConfig,
    risk_limits: RiskLimits,
    macro_events: list,
) -> tuple[bool, str | None]:
    """Same gate, in the same order, as `evaluate_candidates_with_
    risk`'s sequential loop -- just backed by `risk_state`'s
    DB-derived "today so far" instead of in-memory running variables.
    """
    instrument = config.instrument
    if risk_state.has_open_position(session, instrument):
        return False, "position_already_open"

    if not config.capital_independent and risk_state.is_daily_paused(
        session, instrument, now, config.tz_name,
        risk_limits=risk_limits, broker_config=config.broker_config, cost_model=config.cost_model,
    ):
        return False, "daily_loss_paused"

    if macro_events and is_within_macro_blackout(
        candidate.ts, macro_events, risk_limits.macro_blackout_minutes
    ):
        return False, "macro_blackout"

    if is_within_trading_pause(candidate.ts, config.broker_config.trading_hours):
        return False, "outside_trading_hours"

    positions_today = risk_state.positions_opened_today(session, instrument, now, config.tz_name)
    if positions_today >= risk_limits.max_new_positions_per_day:
        return False, "max_positions_per_day"

    min_hold_bars = math.ceil(risk_limits.min_hold_minutes / BAR_MINUTES)
    min_hold_until = candidate.ts + timedelta(minutes=min_hold_bars * BAR_MINUTES)
    forced_exit = next_forced_exit(
        candidate.ts, cutoff_local_time=risk_limits.no_overnight_cutoff_local_time,
        tz_name=config.tz_name,
    )
    if forced_exit < min_hold_until:
        return False, "insufficient_time_before_close"

    return True, None


# pre-mise-rule default, unchanged for NSXUSD/WTI (capital_independent).
_CAPITAL_INDEPENDENT_TAKE_PROFIT_R = Decimal("2.0")


def _stop_and_take_profit(
    candidate: CandidateSignal, config: LiveInstrumentConfig, risk_limits: RiskLimits
) -> tuple[Decimal, Decimal]:
    """The REAL stop/TP every candidate is tracked against: a fixed
    share of the margin posted (the "mise") for an instrument with a
    contract spec, or the candidate's own ATR-based stop with the old
    default ratio when there isn't one yet (`capital_independent`).
    Computed for every candidate, accepted or not -- every one is
    tracked to the same real outcome it would have had.
    """
    if config.capital_independent:
        return Decimal(str(candidate.stop_distance)), _CAPITAL_INDEPENDENT_TAKE_PROFIT_R
    size_decision = size_position(
        risk_limits=risk_limits, broker_config=config.broker_config,
        price_usd=Decimal(str(candidate.entry_price)), usd_to_ils=config.cost_model.usd_to_ils,
    )
    return size_decision.stop_distance_usd, risk_limits.take_profit_r


def _entry_zone(
    candidate: CandidateSignal, trigger_spread: pd.Series, config: LiveInstrumentConfig
) -> tuple[Decimal, Decimal]:
    """The alert's entry zone (min/max price): the real bid/ask spread
    observed around the signal bar's own price -- an already-available
    building block, no new parameter to guess at.
    """
    observed = trigger_spread.get(candidate.ts)
    spread = effective_spread(
        config.cost_model, Decimal(str(observed)) if pd.notna(observed) else None
    )
    half = spread / 2
    price = Decimal(str(candidate.entry_price))
    return price - half, price + half


def _finalize_candidate(
    session: Session,
    candidate: CandidateSignal,
    *,
    entry_price: float,
    config: LiveInstrumentConfig,
    risk_limits: RiskLimits,
    macro_events: list,
    now,
    existing_row,
    ml_confidence: Decimal | None = None,
    ml_n_episodes: int | None = None,
) -> LiveSignalEvent:
    """Confirms a candidate whose next-bar execution price is known --
    runs the Risk Engine gate and computes the real stop/TP from that
    execution price, then either writes a brand-new `BUY`/`SELL`/
    `REJECT` row (`existing_row is None`) or resolves a previously
    `pending` CANDIDATE row into one (`confirm_pending_candidate`).
    """
    accepted, rejection_reason = _risk_gate(
        session, candidate, now=now, config=config, risk_limits=risk_limits,
        macro_events=macro_events,
    )
    signal_state = (
        (SignalState.BUY if candidate.direction == "long" else SignalState.SELL)
        if accepted
        else SignalState.REJECT
    )
    priced_candidate = CandidateSignal(
        ts=candidate.ts, strategy=candidate.strategy, direction=candidate.direction,
        entry_price=entry_price, stop_distance=candidate.stop_distance, reason=candidate.reason,
    )
    stop_distance, take_profit_r = _stop_and_take_profit(priced_candidate, config, risk_limits)

    if existing_row is None:
        open_paper_trade(
            session, priced_candidate,
            instrument=config.instrument, risk_limits=risk_limits, bar_minutes=BAR_MINUTES,
            tz_name=config.tz_name, no_overnight_cutoff=risk_limits.no_overnight_cutoff_local_time,
            signal_state=signal_state, rejection_reason=rejection_reason,
            stop_distance=stop_distance, take_profit_r=take_profit_r,
            ml_confidence=ml_confidence, ml_n_episodes=ml_n_episodes,
        )
    else:
        confirm_pending_candidate(
            session, existing_row,
            entry_price=Decimal(str(entry_price)), risk_limits=risk_limits,
            bar_minutes=BAR_MINUTES, tz_name=config.tz_name,
            no_overnight_cutoff=risk_limits.no_overnight_cutoff_local_time,
            signal_state=signal_state, rejection_reason=rejection_reason,
            stop_distance=stop_distance, take_profit_r=take_profit_r,
        )
    return LiveSignalEvent(
        instrument=config.instrument, strategy=candidate.strategy,
        direction=candidate.direction, ts=candidate.ts, entry_price=entry_price,
        signal_state=signal_state, rejection_reason=rejection_reason,
    )


def _process_candidates(
    session: Session,
    candidates: list[CandidateSignal],
    *,
    trigger_mid: pd.DataFrame,
    trigger_spread: pd.Series,
    config: LiveInstrumentConfig,
    risk_limits: RiskLimits,
    macro_events: list,
    now,
    shadow_scores_by_ts: dict | None = None,
) -> list[LiveSignalEvent]:
    shadow_scores_by_ts = shadow_scores_by_ts or {}
    events: list[LiveSignalEvent] = []
    recent_cutoff = now - NEW_SIGNAL_WINDOW
    for candidate in sorted(candidates, key=lambda c: c.ts):
        if candidate.ts < recent_cutoff:
            continue  # history, not a live signal -- never backfilled
        if open_candidate_exists(session, config.instrument, candidate.strategy, candidate.ts):
            continue
        shadow_score = shadow_scores_by_ts.get(candidate.ts)
        ml_confidence = shadow_score.confidence if shadow_score else None
        ml_n_episodes = shadow_score.n_episodes if shadow_score else None

        execution = next_bar_execution_price(trigger_mid, candidate, config.cost_model)
        if execution is None:
            # No next-bar execution price yet -- push the alert
            # now (CANDIDATE, with its entry zone) and confirm it into
            # BUY/SELL/REJECT once the next bar exists (see
            # `_confirm_pending_candidates`), never on the spot with a
            # guessed price.
            zone_low, zone_high = _entry_zone(candidate, trigger_spread, config)
            open_pending_candidate(
                session, candidate, instrument=config.instrument,
                entry_zone_low=zone_low, entry_zone_high=zone_high,
                ml_confidence=ml_confidence, ml_n_episodes=ml_n_episodes,
            )
            events.append(
                LiveSignalEvent(
                    instrument=config.instrument, strategy=candidate.strategy,
                    direction=candidate.direction, ts=candidate.ts,
                    entry_price=candidate.entry_price,
                    signal_state=SignalState.CANDIDATE, rejection_reason=None,
                )
            )
            continue

        _, entry_price = execution
        events.append(
            _finalize_candidate(
                session, candidate, entry_price=entry_price, config=config,
                risk_limits=risk_limits, macro_events=macro_events, now=now, existing_row=None,
                ml_confidence=ml_confidence, ml_n_episodes=ml_n_episodes,
            )
        )
    if events:
        session.commit()
    return events


def _confirm_pending_candidates(
    session: Session,
    trigger_mid: pd.DataFrame,
    *,
    config: LiveInstrumentConfig,
    risk_limits: RiskLimits,
    macro_events: list,
    now,
) -> list[LiveSignalEvent]:
    """Sweeps every `status="pending"` CANDIDATE row for this
    instrument and resolves the ones whose next bar has arrived since
    they were created -- the common case, since the live engine
    reloads a rolling window each poll rather than just the newest
    bar. A pending row whose next bar still doesn't exist is left
    untouched; it'll be swept again next cycle (a candidate is never
    abandoned in paper mode).
    """
    events: list[LiveSignalEvent] = []
    for row in pending_candidates(session, config.instrument):
        candidate = CandidateSignal(
            ts=row.ts, strategy=row.strategy, direction=row.direction,
            entry_price=float(row.entry_price), stop_distance=float(row.stop_distance),
            reason=row.reason,
        )
        execution = next_bar_execution_price(trigger_mid, candidate, config.cost_model)
        if execution is None:
            continue
        _, entry_price = execution
        events.append(
            _finalize_candidate(
                session, candidate, entry_price=entry_price, config=config,
                risk_limits=risk_limits, macro_events=macro_events, now=now, existing_row=row,
            )
        )
    if events:
        session.commit()
    return events


def _score_shadow_candidates(
    session: Session,
    config: LiveInstrumentConfig,
    trigger_mid: pd.DataFrame,
    filter_mid: pd.DataFrame,
    trigger_spread: pd.Series,
    *,
    macro_events: list,
    today,
) -> dict:
    """Shadow mode: scores every bar currently loaded with
    whatever model `scripts/train_shadow_model.py` last saved for this
    instrument, for display only (`TradeRecord.ml_confidence`) -- this
    NEVER feeds the Risk Engine or `_risk_gate`'s accept/reject
    decision. Returns `{}` untouched (no scoring, no extra DB load at
    all) when no shadow model has been trained yet for this instrument.
    """
    shadow = load_shadow_model(config.instrument)
    if shadow is None:
        return {}

    start = today - timedelta(days=LOOKBACK_DAYS)
    timeframe_ohlc = {"m5": trigger_mid, "h1": filter_mid}
    for tf in SHADOW_EXTRA_TIMEFRAMES:
        mid, _ = load_timeframe(session, config.instrument, tf, start, today)
        timeframe_ohlc[tf.lower()] = mid

    feature_frame = build_feature_frame(
        trigger_mid, timeframe_ohlc=timeframe_ohlc, macro_events=macro_events,
        observed_spread=trigger_spread,
    )
    return score_by_timestamp(shadow, feature_frame)


def _import_live_bars(
    session: Session,
    config: LiveInstrumentConfig,
    *,
    now,
    client: httpx.Client | None,
    capital_client: CapitalComClient | None,
) -> FeedSource:
    """Capital.com first (lower latency than Yahoo's ~10min delay);
    Yahoo whenever Capital.com isn't configured for this
    instrument, or any call to it fails -- never lets a Capital.com
    hiccup (network, auth, session) stop the cycle, since Yahoo staying
    up is what keeps the engine out of WAIT either way.
    """
    if capital_client is not None and config.capital_epic is not None:
        try:
            capital_com_importer.import_m1_live(
                session, config.instrument, config.capital_epic, client=capital_client
            )
            return "capital_com"
        except Exception:
            log.warning(
                "%s: Capital.com feed failed this cycle -- falling back to Yahoo "
                "(PAPER retardé)", config.instrument, exc_info=True,
            )
    import_m1_live(session, config.instrument, config.yahoo_symbol, client=client)
    return "yahoo_fallback"


def run_live_cycle(
    session: Session,
    config: LiveInstrumentConfig,
    *,
    risk_limits: RiskLimits,
    client: httpx.Client | None = None,
    capital_client: CapitalComClient | None = None,
) -> LiveCycleResult:
    """One full poll cycle for `config.instrument`: pull the latest M1
    bars, re-derive M5/H1 from them, catch every still-open paper trade
    up on whatever real bars arrived, then -- if the feed is fresh
    enough (`is_feed_stale`) -- generate fresh candidates
    from the 3 core strategies plus the macro mean-reversion
    hypothesis, risk-gate each new one, and paper-track it.

    A stale feed never stops managing already-open trades (that is
    bookkeeping, not new risk-taking) -- it only suppresses generating
    new candidates, surfaced as `LiveCycleResult.feed_state == "wait"`.

    `client`/`capital_client` are for tests only (mock-transport-backed,
    same convention as `yahoo_importer`) -- production callers pass a
    real, long-lived `CapitalComClient` as `capital_client` (one
    session reused and auto-renewed across cycles, not reopened every
    poll) and leave `client` unset, so Yahoo gets its own real
    `httpx.Client` only when actually used as a fallback.
    """
    now = utcnow()
    feed_source = _import_live_bars(
        session, config, now=now, client=client, capital_client=capital_client
    )
    today = now.date()
    aggregate_range(
        session, config.instrument, today - timedelta(days=1), today,
        timeframes=(TRIGGER_TF, FILTER_TF, *SHADOW_EXTRA_TIMEFRAMES),
    )

    start = today - timedelta(days=LOOKBACK_DAYS)
    trigger_mid, trigger_spread = load_timeframe(
        session, config.instrument, TRIGGER_TF, start, today
    )
    filter_mid, _ = load_timeframe(session, config.instrument, FILTER_TF, start, today)
    trigger_mid = _trim_to_closed_bars(trigger_mid, now, BAR_MINUTES)
    trigger_spread = trigger_spread.reindex(trigger_mid.index)
    filter_mid = _trim_to_closed_bars(filter_mid, now, FILTER_BAR_MINUTES)

    if trigger_mid.empty or filter_mid.empty:
        log.warning(
            "not enough live %s/%s history yet for %s -- skipping this cycle",
            TRIGGER_TF, FILTER_TF, config.instrument,
        )
        return LiveCycleResult(feed_state="wait", events=[], feed_source=feed_source)

    latest_bar_close = trigger_mid.index[-1].to_pydatetime() + timedelta(minutes=BAR_MINUTES)
    log.info(
        "%s: feed=%s, latest closed %s bar -> alert latency %.1fs",
        config.instrument, feed_source, TRIGGER_TF, (now - latest_bar_close).total_seconds(),
    )

    recent_bars = trigger_mid[trigger_mid.index >= now - STALE_TRADE_WINDOW]
    closed = update_open_trades_over_bars(session, config.instrument, recent_bars)
    if closed:
        log.info("%s: %d paper trade(s) closed this cycle", config.instrument, len(closed))

    macro_events = load_macro_events(
        session, today - timedelta(days=1), today + timedelta(days=1)
    )

    # A previously-pending CANDIDATE confirms as soon as its own
    # next bar exists -- independent of whether the feed is stale RIGHT
    # NOW, as long as that one bar already arrived. Still gated below
    # from generating any BRAND NEW candidate while stale.
    confirm_events = _confirm_pending_candidates(
        session, trigger_mid, config=config, risk_limits=risk_limits,
        macro_events=macro_events, now=now,
    )

    if is_feed_stale(trigger_mid.index[-1].to_pydatetime(), now):
        log.warning(
            "%s: feed is stale (last %s bar at %s, now %s) -- WAIT, no new candidates",
            config.instrument, TRIGGER_TF, trigger_mid.index[-1], now,
        )
        return LiveCycleResult(feed_state="wait", events=confirm_events, feed_source=feed_source)

    shadow_scores_by_ts = _score_shadow_candidates(
        session, config, trigger_mid, filter_mid, trigger_spread,
        macro_events=macro_events, today=today,
    )

    all_events: list[LiveSignalEvent] = list(confirm_events)
    for generator in CORE_STRATEGY_GENERATORS.values():
        candidates = generator(trigger_mid, filter_mid)
        all_events += _process_candidates(
            session, candidates, trigger_mid=trigger_mid, trigger_spread=trigger_spread,
            config=config, risk_limits=risk_limits, macro_events=macro_events, now=now,
            shadow_scores_by_ts=shadow_scores_by_ts,
        )

    macro_candidates = hypotheses.generate_macro_mean_reversion_signals(
        trigger_mid, macro_events=macro_events,
    )
    all_events += _process_candidates(
        session, macro_candidates, trigger_mid=trigger_mid, trigger_spread=trigger_spread,
        config=config, risk_limits=risk_limits, macro_events=macro_events, now=now,
        shadow_scores_by_ts=shadow_scores_by_ts,
    )

    return LiveCycleResult(feed_state="ok", events=all_events, feed_source=feed_source)
