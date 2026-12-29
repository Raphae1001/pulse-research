"""Incremental paper-trade tracking: the exact same triple-barrier
rule as `pulse.strategy.labeling.label_triple_barrier` (SL always
live; TP and the time barrier only once the minimum hold has
elapsed), applied one real bar at a time as it actually arrives,
instead of against an already-known future. Every candidate is
tracked to its real outcome (TP, SL or maximum duration) regardless of
whether the Risk Engine accepted it or anyone took it.
"""

import math
from datetime import datetime, time, timedelta
from decimal import Decimal

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from pulse.db.models import SignalState, TradeRecord
from pulse.risk.limits import RiskLimits
from pulse.risk.rules import next_forced_exit
from pulse.strategy.signals import CandidateSignal
from pulse.timeutil import utcnow

DEFAULT_TAKE_PROFIT_R = Decimal("2.0")
DEFAULT_MAX_BARS = 48  # matches evaluate_candidates_with_risk's own default


def open_paper_trade(
    session: Session,
    candidate: CandidateSignal,
    *,
    instrument: str,
    risk_limits: RiskLimits,
    bar_minutes: int,
    tz_name: str,
    no_overnight_cutoff: time,
    signal_state: str,
    rejection_reason: str | None,
    stop_distance: Decimal,
    max_bars: int = DEFAULT_MAX_BARS,
    take_profit_r: Decimal = DEFAULT_TAKE_PROFIT_R,
    ml_confidence: Decimal | None = None,
    ml_n_episodes: int | None = None,
) -> TradeRecord:
    """`stop_distance`/`take_profit_r` are the REAL trade's own, not
    necessarily `candidate.stop_distance` -- the Risk Engine computes a
    fixed stop/TP from the margin posted
    (`pulse.risk.sizing.size_position`) independent of whatever the
    strategy itself reported, for every candidate (accepted or rejected) so
    every tracked outcome reflects what the trade would actually have been.
    Callers without a real margin spec yet (NSXUSD/WTIUSD,
    `capital_independent`) fall back to the candidate's own reported stop
    and the old default TP ratio.
    """
    min_hold_bars = math.ceil(risk_limits.min_hold_minutes / bar_minutes)
    min_hold_until = candidate.ts + timedelta(minutes=min_hold_bars * bar_minutes)
    forced_exit = next_forced_exit(
        candidate.ts, cutoff_local_time=no_overnight_cutoff, tz_name=tz_name
    )
    max_hold_from_bars = candidate.ts + timedelta(minutes=max_bars * bar_minutes)
    max_hold_until = min(forced_exit, max_hold_from_bars)

    row = TradeRecord(
        mode="paper",
        instrument=instrument,
        strategy=candidate.strategy,
        direction=candidate.direction,
        ts=candidate.ts,
        entry_price=Decimal(str(candidate.entry_price)),
        stop_distance=stop_distance,
        take_profit_r=take_profit_r,
        min_hold_until_ts=min_hold_until,
        max_hold_until_ts=max_hold_until,
        signal_state=signal_state,
        rejection_reason=rejection_reason,
        reason=candidate.reason,
        status="open",
        ml_confidence=ml_confidence,
        ml_n_episodes=ml_n_episodes,
        created_at=utcnow(),
    )
    session.add(row)
    session.flush()
    return row


def open_pending_candidate(
    session: Session,
    candidate: CandidateSignal,
    *,
    instrument: str,
    entry_zone_low: Decimal,
    entry_zone_high: Decimal,
    ml_confidence: Decimal | None = None,
    ml_n_episodes: int | None = None,
) -> TradeRecord:
    """A fresh signal with no next-bar execution price yet
    (`pulse.strategy.backtest.next_bar_execution_price` returned
    `None` -- it fired on the newest bar currently loaded). Written
    immediately as `status="pending"`/`signal_state=CANDIDATE` so the
    live alert can be pushed right away, with the entry zone
    computed from the signal bar's own observed spread. Everything
    else here (entry_price, stop/TP, hold deadlines) is a provisional
    placeholder for display only -- `confirm_pending_candidate`
    overwrites it with the real, execution-price-based values once the
    next bar exists.

    Deliberately `status="pending"`, not `"open"`: `update_open_trades*`
    and `risk_state.has_open_position` both filter on `status=="open"`
    (the latter also on `signal_state in TAKEN`), so a pending row is
    never resolved against bars, nor counted as an open position, nor
    counted toward the daily position cap, until confirmed.
    """
    row = TradeRecord(
        mode="paper",
        instrument=instrument,
        strategy=candidate.strategy,
        direction=candidate.direction,
        ts=candidate.ts,
        entry_price=Decimal(str(candidate.entry_price)),
        stop_distance=Decimal(str(candidate.stop_distance)),
        take_profit_r=DEFAULT_TAKE_PROFIT_R,
        min_hold_until_ts=candidate.ts,
        max_hold_until_ts=candidate.ts + timedelta(minutes=DEFAULT_MAX_BARS * 5),
        signal_state=SignalState.CANDIDATE,
        rejection_reason=None,
        reason=candidate.reason,
        entry_zone_low=entry_zone_low,
        entry_zone_high=entry_zone_high,
        status="pending",
        ml_confidence=ml_confidence,
        ml_n_episodes=ml_n_episodes,
        created_at=utcnow(),
    )
    session.add(row)
    session.flush()
    return row


def pending_candidates(session: Session, instrument: str) -> list[TradeRecord]:
    return list(
        session.scalars(
            select(TradeRecord).where(
                TradeRecord.instrument == instrument,
                TradeRecord.mode == "paper",
                TradeRecord.status == "pending",
            )
        ).all()
    )


def confirm_pending_candidate(
    session: Session,
    row: TradeRecord,
    *,
    entry_price: Decimal,
    risk_limits: RiskLimits,
    bar_minutes: int,
    tz_name: str,
    no_overnight_cutoff: time,
    signal_state: str,
    rejection_reason: str | None,
    stop_distance: Decimal,
    max_bars: int = DEFAULT_MAX_BARS,
    take_profit_r: Decimal = DEFAULT_TAKE_PROFIT_R,
) -> TradeRecord:
    """Resolves a `status="pending"` CANDIDATE row (from
    `open_pending_candidate`) into its real `BUY`/`SELL`/`REJECT`
    outcome, now that the next bar's execution price is known: the
    same real stop/TP/hold-deadline computation `open_paper_trade`
    does for a candidate confirmed on the spot, just applied to an
    existing row instead of a new one. Mutates `row` in place and
    flips it to `status="open"` so it starts getting resolved against
    future bars like any other trade.
    """
    min_hold_bars = math.ceil(risk_limits.min_hold_minutes / bar_minutes)
    min_hold_until = row.ts + timedelta(minutes=min_hold_bars * bar_minutes)
    forced_exit = next_forced_exit(row.ts, cutoff_local_time=no_overnight_cutoff, tz_name=tz_name)
    max_hold_from_bars = row.ts + timedelta(minutes=max_bars * bar_minutes)
    max_hold_until = min(forced_exit, max_hold_from_bars)

    row.entry_price = entry_price
    row.stop_distance = stop_distance
    row.take_profit_r = take_profit_r
    row.min_hold_until_ts = min_hold_until
    row.max_hold_until_ts = max_hold_until
    row.signal_state = signal_state
    row.rejection_reason = rejection_reason
    row.status = "open"
    session.flush()
    return row


def open_candidate_exists(session: Session, instrument: str, strategy: str, ts: datetime) -> bool:
    """So re-running signal generation against overlapping data (the
    live engine re-fetches a rolling window each poll, not just brand
    new bars) never opens the same candidate twice. Keyed on `strategy`
    too, not just `(instrument, ts)`: two different strategies can
    legitimately both fire on the exact same bar, and that is two
    distinct candidates to track, not a duplicate of one.
    """
    return (
        session.scalar(
            select(TradeRecord.id)
            .where(
                TradeRecord.instrument == instrument,
                TradeRecord.mode == "paper",
                TradeRecord.strategy == strategy,
                TradeRecord.ts == ts,
            )
            .limit(1)
        )
        is not None
    )


def _resolve_against_bar(
    trade: TradeRecord, bar_ts: datetime, bar_high: float, bar_low: float, bar_close: float
) -> bool:
    """Checks one open `trade` against one real bar, mutating it in
    place if the bar resolves it. SL is checked first and always (if a
    bar touches both barriers, SL wins -- the same conservative
    assumption `label_triple_barrier` makes when intrabar order is
    unknown); TP and the time barrier only once past
    `min_hold_until_ts`. Returns whether this bar closed the trade.
    """
    if bar_ts <= trade.ts:
        return False  # a bar at/before entry never resolves it

    entry = float(trade.entry_price)
    stop = float(trade.stop_distance)
    tp_r = float(trade.take_profit_r)
    if trade.direction == "long":
        sl_price = entry - stop
        tp_price = entry + tp_r * stop
        hit_sl = bar_low <= sl_price
        hit_tp = bar_high >= tp_price
    else:
        sl_price = entry + stop
        tp_price = entry - tp_r * stop
        hit_sl = bar_high >= sl_price
        hit_tp = bar_low <= tp_price

    if hit_sl:
        trade.status = "closed"
        trade.outcome = "sl"
        trade.exit_ts = bar_ts
        trade.exit_price = Decimal(str(sl_price))
        trade.r_multiple_gross = Decimal("-1.0")
        return True

    if bar_ts < trade.min_hold_until_ts:
        return False  # TP and the time barrier don't exist yet

    if hit_tp:
        trade.status = "closed"
        trade.outcome = "tp"
        trade.exit_ts = bar_ts
        trade.exit_price = Decimal(str(tp_price))
        trade.r_multiple_gross = trade.take_profit_r
        return True

    if bar_ts >= trade.max_hold_until_ts:
        r = (
            (bar_close - entry) / stop if trade.direction == "long" else (entry - bar_close) / stop
        )
        trade.status = "closed"
        trade.outcome = "time"
        trade.exit_ts = bar_ts
        trade.exit_price = Decimal(str(bar_close))
        trade.r_multiple_gross = Decimal(str(round(r, 4)))
        return True

    return False


def update_open_trades(
    session: Session, instrument: str, bar_ts: datetime, bar_high: float, bar_low: float,
    bar_close: float,
) -> list[TradeRecord]:
    """Checks every open paper trade for `instrument` against one new
    real bar. Returns the trades just closed by this bar.
    """
    open_trades = session.scalars(
        select(TradeRecord).where(
            TradeRecord.instrument == instrument, TradeRecord.status == "open"
        )
    ).all()

    closed = [
        trade
        for trade in open_trades
        if _resolve_against_bar(trade, bar_ts, bar_high, bar_low, bar_close)
    ]
    if closed:
        session.commit()
    return closed


def update_open_trades_over_bars(
    session: Session, instrument: str, bars: pd.DataFrame
) -> list[TradeRecord]:
    """Like `update_open_trades`, but applied to several consecutive
    real bars (`bars` indexed by ts, columns high/low/close) in one
    pass -- for catching an open trade up on everything that happened
    while the live engine wasn't polling (a missed poll, a restart),
    rather than only ever checking the single latest bar and silently
    skipping whatever came before it.
    """
    open_trades = list(
        session.scalars(
            select(TradeRecord).where(
                TradeRecord.instrument == instrument, TradeRecord.status == "open"
            )
        ).all()
    )

    closed: list[TradeRecord] = []
    for ts, row in bars.iterrows():
        if not open_trades:
            break
        still_open = [t for t in open_trades if t.status == "open"]
        for trade in still_open:
            if _resolve_against_bar(
                trade, ts, float(row["high"]), float(row["low"]), float(row["close"])
            ):
                closed.append(trade)
        open_trades = still_open

    if closed:
        session.commit()
    return closed
