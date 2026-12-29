import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from pulse.broker_config import load_broker_config
from pulse.db.models import SignalState, TradeRecord
from pulse.live.risk_state import (
    daily_pnl_ils_today,
    has_open_position,
    is_daily_paused,
    positions_opened_today,
    stops_today_count,
)
from pulse.risk.limits import RiskLimits
from pulse.risk.sizing import size_position
from pulse.strategy.costs import CostModel
from pulse.timeutil import utcnow

INSTRUMENT = "XAUUSD"
TZ_NAME = "Asia/Jerusalem"
BROKER_CONFIG = load_broker_config()
COST_MODEL = CostModel.from_broker_config(BROKER_CONFIG)
ENTRY_PRICE = Decimal("2000")

# Local midday Asia/Jerusalem (winter, UTC+2) on 2026-01-05.
TODAY_LOCAL_MIDDAY_UTC = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)


def _trade(
    session,
    *,
    ts: datetime,
    mode: str = "paper",
    signal_state: str = SignalState.BUY,
    status: str = "open",
    outcome: str | None = None,
    r_multiple_gross: Decimal | None = None,
    stop_distance: Decimal = Decimal("1.0"),
) -> TradeRecord:
    row = TradeRecord(
        mode=mode,
        instrument=INSTRUMENT,
        strategy="trend_pullback",
        direction="long",
        ts=ts,
        entry_price=ENTRY_PRICE,
        stop_distance=stop_distance,
        take_profit_r=Decimal("2.0"),
        min_hold_until_ts=ts + timedelta(minutes=15),
        max_hold_until_ts=ts + timedelta(hours=4),
        signal_state=signal_state,
        rejection_reason=None,
        reason="test",
        status=status,
        outcome=outcome or ("tp" if status == "closed" else None),
        exit_ts=ts + timedelta(minutes=30) if status == "closed" else None,
        r_multiple_gross=r_multiple_gross,
        created_at=utcnow(),
    )
    session.add(row)
    session.flush()
    return row


def test_has_open_position_is_false_with_no_trades(session):
    assert has_open_position(session, INSTRUMENT) is False


def test_has_open_position_is_true_for_an_open_accepted_paper_trade(session):
    _trade(session, ts=TODAY_LOCAL_MIDDAY_UTC)
    assert has_open_position(session, INSTRUMENT) is True


def test_has_open_position_ignores_a_rejected_candidate(session):
    _trade(session, ts=TODAY_LOCAL_MIDDAY_UTC, signal_state=SignalState.REJECT)
    assert has_open_position(session, INSTRUMENT) is False


def test_has_open_position_ignores_a_closed_trade(session):
    _trade(session, ts=TODAY_LOCAL_MIDDAY_UTC, status="closed", r_multiple_gross=Decimal("2.0"))
    assert has_open_position(session, INSTRUMENT) is False


def test_has_open_position_ignores_a_different_instrument(session):
    row = _trade(session, ts=TODAY_LOCAL_MIDDAY_UTC)
    row.instrument = "NSXUSD"
    session.flush()
    assert has_open_position(session, INSTRUMENT) is False


def test_positions_opened_today_counts_only_todays_accepted_trades(session):
    _trade(session, ts=TODAY_LOCAL_MIDDAY_UTC)
    _trade(session, ts=TODAY_LOCAL_MIDDAY_UTC + timedelta(hours=1))
    _trade(session, ts=TODAY_LOCAL_MIDDAY_UTC - timedelta(days=1))  # yesterday
    _trade(session, ts=TODAY_LOCAL_MIDDAY_UTC, signal_state=SignalState.REJECT)

    count = positions_opened_today(session, INSTRUMENT, TODAY_LOCAL_MIDDAY_UTC, TZ_NAME)
    assert count == 2


def test_stops_today_count_counts_only_closed_sl_outcomes(session):
    _trade(session, ts=TODAY_LOCAL_MIDDAY_UTC, status="closed", outcome="sl")
    _trade(
        session, ts=TODAY_LOCAL_MIDDAY_UTC + timedelta(hours=1), status="closed", outcome="tp",
    )
    _trade(session, ts=TODAY_LOCAL_MIDDAY_UTC + timedelta(hours=2))  # still open
    _trade(
        session, ts=TODAY_LOCAL_MIDDAY_UTC - timedelta(days=1), status="closed", outcome="sl",
    )  # yesterday

    count = stops_today_count(session, INSTRUMENT, TODAY_LOCAL_MIDDAY_UTC, TZ_NAME)
    assert count == 1


def test_daily_pnl_ils_today_sums_closed_trades_weighted_by_real_risk_ils(session):
    _trade(session, ts=TODAY_LOCAL_MIDDAY_UTC, status="closed", r_multiple_gross=Decimal("2.0"))
    _trade(
        session, ts=TODAY_LOCAL_MIDDAY_UTC + timedelta(hours=1), status="closed",
        r_multiple_gross=Decimal("-1.0"),
    )
    pnl = daily_pnl_ils_today(
        session, INSTRUMENT, TODAY_LOCAL_MIDDAY_UTC, TZ_NAME,
        risk_limits=RiskLimits(), broker_config=BROKER_CONFIG, cost_model=COST_MODEL,
    )
    size_decision = size_position(
        risk_limits=RiskLimits(), broker_config=BROKER_CONFIG, price_usd=ENTRY_PRICE,
        usd_to_ils=COST_MODEL.usd_to_ils,
    )
    assert pnl == (Decimal("2.0") + Decimal("-1.0")) * size_decision.risk_ils


def test_daily_pnl_ils_today_ignores_still_open_trades(session):
    _trade(session, ts=TODAY_LOCAL_MIDDAY_UTC)  # open, no r_multiple_gross yet
    pnl = daily_pnl_ils_today(
        session, INSTRUMENT, TODAY_LOCAL_MIDDAY_UTC, TZ_NAME,
        risk_limits=RiskLimits(), broker_config=BROKER_CONFIG, cost_model=COST_MODEL,
    )
    assert pnl == Decimal("0")


def test_is_daily_paused_is_false_with_no_losses(session):
    _trade(session, ts=TODAY_LOCAL_MIDDAY_UTC, status="closed", r_multiple_gross=Decimal("-1.0"))
    assert (
        is_daily_paused(
            session, INSTRUMENT, TODAY_LOCAL_MIDDAY_UTC, TZ_NAME,
            risk_limits=RiskLimits(max_stops_per_day=10), broker_config=BROKER_CONFIG,
            cost_model=COST_MODEL,
        )
        is False
    )


def test_is_daily_paused_true_once_max_stops_per_day_is_reached(session):
    limits = RiskLimits(max_stops_per_day=2)
    for i in range(2):
        _trade(
            session, ts=TODAY_LOCAL_MIDDAY_UTC + timedelta(hours=i), status="closed",
            outcome="sl", r_multiple_gross=Decimal("-1.0"),
        )
    assert (
        is_daily_paused(
            session, INSTRUMENT, TODAY_LOCAL_MIDDAY_UTC, TZ_NAME,
            risk_limits=limits, broker_config=BROKER_CONFIG, cost_model=COST_MODEL,
        )
        is True
    )


def test_is_daily_paused_true_once_the_nis_loss_threshold_is_reached(session):
    limits = RiskLimits(max_stops_per_day=50)  # high enough to not fire first
    size_decision = size_position(
        risk_limits=limits, broker_config=BROKER_CONFIG, price_usd=ENTRY_PRICE,
        usd_to_ils=COST_MODEL.usd_to_ils,
    )
    n_trades = math.ceil(limits.daily_loss_pause_ils / size_decision.risk_ils)
    for i in range(n_trades):
        _trade(
            session, ts=TODAY_LOCAL_MIDDAY_UTC + timedelta(hours=i), status="closed",
            outcome="time", r_multiple_gross=Decimal("-1.0"),
        )
    assert (
        is_daily_paused(
            session, INSTRUMENT, TODAY_LOCAL_MIDDAY_UTC, TZ_NAME,
            risk_limits=limits, broker_config=BROKER_CONFIG, cost_model=COST_MODEL,
        )
        is True
    )
