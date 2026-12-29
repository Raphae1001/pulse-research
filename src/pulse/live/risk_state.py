"""Live Risk Engine state, derived from the `trades` table instead of
an in-memory loop: the backtest's `evaluate_candidates_with_risk`
tracks `positions_today`/`stops_today`/`daily_loss_ils`/`open_until_ts`
in local variables across one sequential pass over a known candidate
list, which only works because a backtest runs start-to-finish in one
process. The live engine runs continuously, can be killed and
restarted at any point and must resume on its own (no replay, no lost
state), so its state has to live in the database it already writes to,
not in memory.

Every function here re-derives its answer from `trades` rows for
"today" (`risk_rules.local_date`, same local day the backtest uses)
each time it's called -- a few DB rows at most, cheap to recompute
on every signal check rather than caching.
"""

from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from pulse.broker_config import BrokerConfig
from pulse.db.models import SignalState, TradeRecord
from pulse.risk.limits import RiskLimits
from pulse.risk.rules import local_date
from pulse.risk.sizing import size_position
from pulse.strategy.costs import CostModel

PAPER_MODE = "paper"


def has_open_position(session: Session, instrument: str) -> bool:
    """A real open position right now -- unlike the backtest's
    `exit_ts`-based check (which can look ahead because the whole
    future is already known), live trading only ever knows "is
    something open", never a not-yet-happened exit time.
    """
    return (
        session.scalar(
            select(TradeRecord.id)
            .where(
                TradeRecord.instrument == instrument,
                TradeRecord.mode == PAPER_MODE,
                TradeRecord.signal_state.in_(SignalState.TAKEN),
                TradeRecord.status == "open",
            )
            .limit(1)
        )
        is not None
    )


def _todays_accepted_trades(
    session: Session, instrument: str, now: datetime, tz_name: str
) -> list[TradeRecord]:
    today = local_date(now, tz_name)
    window_start = now - timedelta(days=2)  # comfortably covers any timezone shift
    rows = session.scalars(
        select(TradeRecord).where(
            TradeRecord.instrument == instrument,
            TradeRecord.mode == PAPER_MODE,
            TradeRecord.signal_state.in_(SignalState.TAKEN),
            TradeRecord.ts >= window_start,
        )
    ).all()
    return [t for t in rows if local_date(t.ts, tz_name) == today]


def positions_opened_today(
    session: Session, instrument: str, now: datetime, tz_name: str
) -> int:
    return len(_todays_accepted_trades(session, instrument, now, tz_name))


def stops_today_count(session: Session, instrument: str, now: datetime, tz_name: str) -> int:
    """What `max_stops_per_day` counts: full stop-loss closes only, not
    time/TP exits."""
    return sum(
        1
        for trade in _todays_accepted_trades(session, instrument, now, tz_name)
        if trade.status == "closed" and trade.outcome == "sl"
    )


def daily_pnl_ils_today(
    session: Session,
    instrument: str,
    now: datetime,
    tz_name: str,
    *,
    risk_limits: RiskLimits,
    broker_config: BrokerConfig,
    cost_model: CostModel,
) -> Decimal:
    """Same quantity the backtest's `daily_loss_ils` tracks -- gross R
    multiples (the real triple-barrier outcome, before costs, exactly
    like `evaluate_candidates_with_risk`) times the real NIS risked on
    each trade (`pulse.risk.sizing.size_position`, re-derived from the
    stored `entry_price` rather than persisted, since it's a pure
    function of already-stored data and the instrument's real margin
    spec). Positive means net gain, negative means net loss -- the
    `daily_loss_pause_ils` pause checks this against zero, not a lock
    threshold used as a comparison baseline.
    """
    total = Decimal("0")
    for trade in _todays_accepted_trades(session, instrument, now, tz_name):
        if trade.status != "closed" or trade.r_multiple_gross is None:
            continue
        size_decision = size_position(
            risk_limits=risk_limits, broker_config=broker_config,
            price_usd=trade.entry_price, usd_to_ils=cost_model.usd_to_ils,
        )
        total += trade.r_multiple_gross * size_decision.risk_ils
    return total


def is_daily_paused(
    session: Session,
    instrument: str,
    now: datetime,
    tz_name: str,
    *,
    risk_limits: RiskLimits,
    broker_config: BrokerConfig,
    cost_model: CostModel,
) -> bool:
    """Stop for the day once EITHER `max_stops_per_day` full stop-losses OR
    `daily_loss_pause_ils` NIS of net loss is reached today -- whichever
    comes first, same as the backtest's sequential walk.
    """
    if stops_today_count(session, instrument, now, tz_name) >= risk_limits.max_stops_per_day:
        return True
    pnl = daily_pnl_ils_today(
        session, instrument, now, tz_name,
        risk_limits=risk_limits, broker_config=broker_config, cost_model=cost_model,
    )
    return -pnl >= risk_limits.daily_loss_pause_ils
