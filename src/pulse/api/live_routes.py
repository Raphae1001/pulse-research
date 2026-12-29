"""Dashboard / Signals / Risk Center -- the PWA's three read-only
views onto the live engine's own state (`pulse.live.engine`,
`pulse.live.risk_state`). Every endpoint here sits behind the session
cookie (`get_current_user`): this is the user's own trading data, not
public.

Known simplification: whether a strategy has passed Porte A (the
acceptance gate, `pulse.strategy.backtest.evaluate_porte_a`) is not (yet)
derived automatically from the `trials` registry -- across every real
test run so far (XAUUSD/NSXUSD/WTIUSD, the 3 rule-based strategies and
every pre-registered hypothesis), none has, so `PORTE_A_PASSED` is
hardcoded `False` rather than built out on a fact that has never once
been true. Revisit this the day a strategy's held-out test result
actually clears Porte A.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from pulse.auth.dependencies import get_current_user
from pulse.db.models import Candle, MacroEvent, SignalState, TradeRecord
from pulse.db.session import get_session
from pulse.live import risk_state
from pulse.live.alert_format import compute_alert_fields
from pulse.live.config import LIVE_INSTRUMENTS, RISK_LIMITS
from pulse.risk.rules import is_within_macro_blackout, local_date
from pulse.risk.sizing import size_position
from pulse.timeutil import utcnow

# An alert is valid for 2 minutes, then expires on its own -- a live
# display concept only (see pulse.db.models.SignalState's docstring):
# never written to the DB, computed here from `created_at` at read
# time. Known, documented gap: confirmation into BUY/SELL/REJECT can
# itself take up to one M5 bar (see pulse.live.paper's pending-
# candidate mechanism) -- longer than this 2-minute window in the
# worst case. That is the system's own M5 resolution limit, not
# something this endpoint can shrink; flagged honestly rather than
# silently claimed as met.
ALERT_VALIDITY = timedelta(minutes=2)

router = APIRouter(dependencies=[Depends(get_current_user)])

PORTE_A_PASSED = False  # see module docstring
PAPER_BANNER = "PAPER -- non valide"

DEFAULT_SIGNALS_LIMIT = 100
MAX_SIGNALS_LIMIT = 500


class InstrumentRiskState(BaseModel):
    instrument: str
    capital_independent: bool
    has_open_position: bool
    positions_opened_today: int
    max_new_positions_per_day: int
    stops_today: int | None
    max_stops_per_day: int
    daily_pnl_ils_today: Decimal | None
    is_daily_paused: bool
    last_signal_ts: datetime | None


class DashboardResponse(BaseModel):
    paper_banner: str
    porte_a_passed: bool
    instruments: list[InstrumentRiskState]


def _instrument_state(session: Session, config) -> InstrumentRiskState:
    now = utcnow()
    daily_pnl = None
    stops_today = None
    paused = False
    if not config.capital_independent:
        daily_pnl = risk_state.daily_pnl_ils_today(
            session, config.instrument, now, config.tz_name,
            risk_limits=RISK_LIMITS, broker_config=config.broker_config,
            cost_model=config.cost_model,
        ).quantize(Decimal("0.0001"))
        stops_today = risk_state.stops_today_count(session, config.instrument, now, config.tz_name)
        paused = risk_state.is_daily_paused(
            session, config.instrument, now, config.tz_name,
            risk_limits=RISK_LIMITS, broker_config=config.broker_config,
            cost_model=config.cost_model,
        )
    last_signal_ts = session.scalar(
        select(TradeRecord.ts)
        .where(TradeRecord.instrument == config.instrument, TradeRecord.mode == "paper")
        .order_by(TradeRecord.ts.desc())
        .limit(1)
    )
    return InstrumentRiskState(
        instrument=config.instrument,
        capital_independent=config.capital_independent,
        has_open_position=risk_state.has_open_position(session, config.instrument),
        positions_opened_today=risk_state.positions_opened_today(
            session, config.instrument, now, config.tz_name
        ),
        max_new_positions_per_day=RISK_LIMITS.max_new_positions_per_day,
        stops_today=stops_today,
        max_stops_per_day=RISK_LIMITS.max_stops_per_day,
        daily_pnl_ils_today=daily_pnl,
        is_daily_paused=paused,
        last_signal_ts=last_signal_ts,
    )


@router.get("/dashboard/summary", response_model=DashboardResponse)
def dashboard_summary(session: Annotated[Session, Depends(get_session)]) -> DashboardResponse:
    return DashboardResponse(
        paper_banner=PAPER_BANNER,
        porte_a_passed=PORTE_A_PASSED,
        instruments=[_instrument_state(session, config) for config in LIVE_INSTRUMENTS],
    )


class SignalOut(BaseModel):
    id: int
    instrument: str
    strategy: str
    reason: str  # one sentence: why the signal was generated
    direction: str
    direction_label: str  # "ACHETE" / "VENDS"
    ts: datetime
    entry_price: Decimal
    ml_confidence: Decimal | None  # null until a shadow model has scored the row
    ml_n_episodes: int | None  # KNN shadow model's own independent-episode count, same lifecycle
    size_oz: Decimal | None  # null when capital_independent (no real contract spec yet)
    stake_ils: Decimal | None
    entry_zone_low: Decimal | None
    entry_zone_high: Decimal | None
    stop_price: Decimal | None
    stop_loss_ils: Decimal | None
    stop_loss_pct_of_mise: Decimal | None
    take_profit_price: Decimal | None
    take_profit_gain_ils: Decimal | None
    take_profit_gain_pct_of_mise: Decimal | None
    created_at: datetime
    valid_until: datetime  # created_at + 2min, see ALERT_VALIDITY
    is_expired: bool  # time-based only -- see ALERT_VALIDITY's docstring
    signal_state: str
    rejection_reason: str | None
    status: str
    outcome: str | None
    exit_ts: datetime | None
    r_multiple_gross: Decimal | None
    taken: bool | None  # the "pris / pas pris" (taken or not) button, null = not yet answered

    model_config = {"from_attributes": True}


def _signal_out(row: TradeRecord, *, now: datetime) -> SignalOut:
    fields = compute_alert_fields(row)

    valid_until = row.created_at + ALERT_VALIDITY
    return SignalOut(
        id=row.id,
        instrument=row.instrument,
        strategy=row.strategy,
        reason=row.reason,
        direction=row.direction,
        direction_label=fields.direction_label,
        ts=row.ts,
        entry_price=row.entry_price,
        ml_confidence=row.ml_confidence,
        ml_n_episodes=row.ml_n_episodes,
        size_oz=fields.size_oz,
        stake_ils=fields.stake_ils,
        entry_zone_low=row.entry_zone_low,
        entry_zone_high=row.entry_zone_high,
        stop_price=fields.stop_price,
        stop_loss_ils=fields.stop_loss_ils,
        stop_loss_pct_of_mise=fields.stop_loss_pct_of_mise,
        take_profit_price=fields.take_profit_price,
        take_profit_gain_ils=fields.take_profit_gain_ils,
        take_profit_gain_pct_of_mise=fields.take_profit_gain_pct_of_mise,
        created_at=row.created_at,
        valid_until=valid_until,
        is_expired=row.signal_state == SignalState.CANDIDATE and now > valid_until,
        signal_state=row.signal_state,
        rejection_reason=row.rejection_reason,
        status=row.status,
        outcome=row.outcome,
        exit_ts=row.exit_ts,
        r_multiple_gross=row.r_multiple_gross,
        taken=row.taken,
    )


@router.get("/signals", response_model=list[SignalOut])
def list_signals(
    session: Annotated[Session, Depends(get_session)],
    instrument: str | None = None,
    status_filter: Annotated[
        Literal["pending", "open", "closed"] | None, Query(alias="status")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_SIGNALS_LIMIT)] = DEFAULT_SIGNALS_LIMIT,
) -> list[SignalOut]:
    query = select(TradeRecord).where(TradeRecord.mode == "paper")
    if instrument:
        query = query.where(TradeRecord.instrument == instrument)
    if status_filter:
        query = query.where(TradeRecord.status == status_filter)
    query = query.order_by(TradeRecord.ts.desc()).limit(limit)
    now = utcnow()
    return [_signal_out(row, now=now) for row in session.scalars(query).all()]


class TakenPatchIn(BaseModel):
    taken: bool


@router.patch("/signals/{signal_id}/taken", response_model=SignalOut)
def set_signal_taken(
    signal_id: int, body: TakenPatchIn, session: Annotated[Session, Depends(get_session)]
) -> SignalOut:
    """The "J'ai pris ce trade" / "Je l'ai ignore" buttons -- only ever
    flips this flag. Entering the REAL entry/exit price for a taken trade
    is the Journal's own job (`pulse.api.journal_routes`), not this
    endpoint.
    """
    row = session.get(TradeRecord, signal_id)
    if row is None or row.mode != "paper":
        raise HTTPException(404, "signal not found")
    row.taken = body.taken
    session.commit()
    return _signal_out(row, now=utcnow())


# More than 2 M5 bars behind -- the same staleness bound the
# live engine itself uses (pulse.live.engine.MAX_STALE_BARS), re-derived
# here from the latest M1 candle's own age rather than imported, since
# this is a read-only display concern, not a live-cycle decision.
LIVE_FEED_STALE_AFTER = timedelta(minutes=10)
TRIGGER_BAR_MINUTES = 5


class QuoteOut(BaseModel):
    bid: Decimal | None
    ask: Decimal | None
    spread: Decimal | None
    daily_change_pct: Decimal | None
    quote_ts: datetime | None
    quote_age_seconds: float | None


class FeedStatusOut(BaseModel):
    state: Literal["ok", "stale", "unknown"]
    source: str | None


class UpcomingMacroEventOut(BaseModel):
    event_type: str
    occurred_at: datetime
    minutes_until: float
    in_blackout_window: bool


class OpenPositionOut(BaseModel):
    id: int
    instrument: str
    direction_label: str
    entry_price: Decimal
    current_price: Decimal | None
    pnl_ils: Decimal | None
    stop_price: Decimal
    take_profit_price: Decimal
    distance_to_stop: Decimal | None
    distance_to_take_profit: Decimal | None
    opened_at: datetime
    elapsed_minutes: float
    exit_allowed_at: datetime
    taken: bool | None


class DailySummaryOut(BaseModel):
    signals_generated: int
    signals_taken: int
    paper_result_ils: Decimal
    paper_result_r: Decimal
    daily_loss_remaining_ils: Decimal | None


class InstrumentLiveOut(BaseModel):
    instrument: str
    weekend_closure_likely: bool  # day-of-week heuristic, not a verified broker calendar
    feed: FeedStatusOut
    quote: QuoteOut
    current_signal: SignalOut | None
    no_signal_reason: str | None
    open_position: OpenPositionOut | None
    daily: DailySummaryOut


class LiveOverviewOut(BaseModel):
    mode_banner: str
    server_time_utc: datetime
    israel_time: str
    instruments: list[InstrumentLiveOut]
    upcoming_macro_events: list[UpcomingMacroEventOut]


def _latest_candles(session: Session, instrument: str, now: datetime):
    today_start = now - timedelta(hours=26)  # comfortably covers "today" plus timezone slack
    rows = session.execute(
        select(Candle.ts, Candle.close_bid, Candle.close_ask, Candle.source)
        .where(
            Candle.instrument == instrument, Candle.timeframe == "M1", Candle.ts >= today_start,
        )
        .order_by(Candle.ts)
    ).all()
    return rows


def _quote_and_feed(
    session: Session, instrument: str, now: datetime
) -> tuple[QuoteOut, FeedStatusOut]:
    rows = _latest_candles(session, instrument, now)
    if not rows:
        return (
            QuoteOut(bid=None, ask=None, spread=None, daily_change_pct=None,
                     quote_ts=None, quote_age_seconds=None),
            FeedStatusOut(state="unknown", source=None),
        )
    last = rows[-1]
    age_seconds = (now - last.ts).total_seconds()
    spread = (last.close_ask - last.close_bid) if last.close_ask is not None else None
    day_open = rows[0].close_bid
    daily_change_pct = (
        ((last.close_bid - day_open) / day_open * 100) if day_open else None
    )
    feed_state = "ok" if age_seconds <= LIVE_FEED_STALE_AFTER.total_seconds() else "stale"
    daily_change_rounded = (
        daily_change_pct.quantize(Decimal("0.01")) if daily_change_pct else None
    )
    return (
        QuoteOut(
            bid=last.close_bid, ask=last.close_ask, spread=spread,
            daily_change_pct=daily_change_rounded,
            quote_ts=last.ts, quote_age_seconds=age_seconds,
        ),
        FeedStatusOut(state=feed_state, source=last.source),
    )


def _upcoming_macro_events(session: Session, now: datetime) -> list[UpcomingMacroEventOut]:
    rows = session.scalars(
        select(MacroEvent)
        .where(MacroEvent.occurred_at >= now, MacroEvent.occurred_at <= now + timedelta(days=3))
        .order_by(MacroEvent.occurred_at)
        .limit(5)
    ).all()
    blackout = timedelta(minutes=RISK_LIMITS.macro_blackout_minutes)
    return [
        UpcomingMacroEventOut(
            event_type=row.event_type, occurred_at=row.occurred_at,
            minutes_until=(row.occurred_at - now).total_seconds() / 60,
            in_blackout_window=(row.occurred_at - now) <= blackout,
        )
        for row in rows
    ]


def _no_signal_reason(
    session: Session, config, now: datetime, feed: FeedStatusOut, weekend_closure_likely: bool,
) -> str:
    if weekend_closure_likely:
        return "marche probablement ferme (week-end)"
    if feed.state != "ok":
        return "donnees perimees"
    if not config.capital_independent and risk_state.is_daily_paused(
        session, config.instrument, now, config.tz_name,
        risk_limits=RISK_LIMITS, broker_config=config.broker_config,
        cost_model=config.cost_model,
    ):
        return "perte journaliere atteinte -- pause active"
    macro_events = [e.occurred_at for e in _upcoming_macro_events(session, now - timedelta(days=3))]
    if is_within_macro_blackout(now, macro_events, RISK_LIMITS.macro_blackout_minutes):
        return "pause macro en cours (+/-15 min autour d'une annonce)"
    return "aucune configuration exploitable actuellement"


def _open_position(session: Session, config, now: datetime) -> OpenPositionOut | None:
    row = session.scalar(
        select(TradeRecord)
        .where(
            TradeRecord.instrument == config.instrument, TradeRecord.mode == "paper",
            TradeRecord.status == "open", TradeRecord.signal_state.in_(SignalState.TAKEN),
        )
        .order_by(TradeRecord.ts.desc())
        .limit(1)
    )
    if row is None:
        return None

    rows = _latest_candles(session, config.instrument, now)
    current_price = rows[-1].close_bid if rows else None

    price_places = Decimal("0.00001")
    stop_price = (
        row.entry_price - row.stop_distance if row.direction == "long"
        else row.entry_price + row.stop_distance
    ).quantize(price_places)
    take_profit_price = (
        row.entry_price + row.stop_distance * row.take_profit_r if row.direction == "long"
        else row.entry_price - row.stop_distance * row.take_profit_r
    ).quantize(price_places)

    pnl_ils = distance_to_stop = distance_to_take_profit = None
    if current_price is not None:
        distance_to_stop = abs(current_price - stop_price)
        distance_to_take_profit = abs(take_profit_price - current_price)
        if not config.capital_independent:
            move = (
                current_price - row.entry_price if row.direction == "long"
                else row.entry_price - current_price
            )
            r_multiple = move / row.stop_distance
            size_decision = size_position(
                risk_limits=RISK_LIMITS, broker_config=config.broker_config,
                price_usd=row.entry_price, usd_to_ils=config.cost_model.usd_to_ils,
            )
            pnl_ils = (r_multiple * size_decision.risk_ils).quantize(Decimal("0.01"))

    return OpenPositionOut(
        id=row.id, instrument=row.instrument,
        direction_label="ACHETE" if row.direction == "long" else "VENDS",
        entry_price=row.entry_price, current_price=current_price, pnl_ils=pnl_ils,
        stop_price=stop_price, take_profit_price=take_profit_price,
        distance_to_stop=distance_to_stop, distance_to_take_profit=distance_to_take_profit,
        opened_at=row.ts, elapsed_minutes=(now - row.ts).total_seconds() / 60,
        exit_allowed_at=row.min_hold_until_ts, taken=row.taken,
    )


def _daily_summary(session: Session, config, now: datetime) -> DailySummaryOut:
    today = local_date(now, config.tz_name)
    window_start = now - timedelta(days=2)
    todays_rows = [
        t for t in session.scalars(
            select(TradeRecord).where(
                TradeRecord.instrument == config.instrument, TradeRecord.mode == "paper",
                TradeRecord.ts >= window_start,
            )
        ).all()
        if local_date(t.ts, config.tz_name) == today
    ]
    signals_taken = [t for t in todays_rows if t.signal_state in SignalState.TAKEN]

    paper_result_ils = Decimal("0")
    paper_result_r = Decimal("0")
    daily_loss_remaining = None
    if not config.capital_independent:
        for trade in signals_taken:
            if trade.status != "closed" or trade.r_multiple_gross is None:
                continue
            size_decision = size_position(
                risk_limits=RISK_LIMITS, broker_config=config.broker_config,
                price_usd=trade.entry_price, usd_to_ils=config.cost_model.usd_to_ils,
            )
            paper_result_ils += trade.r_multiple_gross * size_decision.risk_ils
            paper_result_r += trade.r_multiple_gross
        daily_loss_remaining = max(
            Decimal("0"), RISK_LIMITS.daily_loss_pause_ils + paper_result_ils
        )

    return DailySummaryOut(
        signals_generated=len(todays_rows), signals_taken=len(signals_taken),
        paper_result_ils=paper_result_ils.quantize(Decimal("0.01")),
        paper_result_r=paper_result_r.quantize(Decimal("0.0001")),
        daily_loss_remaining_ils=(
            daily_loss_remaining.quantize(Decimal("0.01")) if daily_loss_remaining is not None
            else None
        ),
    )


def _current_signal(session: Session, config, now: datetime) -> SignalOut | None:
    row = session.scalar(
        select(TradeRecord)
        .where(
            TradeRecord.instrument == config.instrument, TradeRecord.mode == "paper",
            TradeRecord.status.in_(("pending", "open")),
            TradeRecord.ts >= now - timedelta(hours=6),
        )
        .order_by(TradeRecord.ts.desc())
        .limit(1)
    )
    if row is None:
        return None
    out = _signal_out(row, now=now)
    if out.is_expired and out.status == "pending":
        return None
    return out


@router.get("/live/overview", response_model=LiveOverviewOut)
def live_overview(session: Annotated[Session, Depends(get_session)]) -> LiveOverviewOut:
    now = utcnow()
    israel_now = now.astimezone(ZoneInfo("Asia/Jerusalem"))
    instruments = []
    for config in LIVE_INSTRUMENTS:
        quote, feed = _quote_and_feed(session, config.instrument, now)
        weekend_closure_likely = israel_now.weekday() == 5  # Saturday (heuristic, see field doc)
        open_position = _open_position(session, config, now)
        current_signal = None if open_position else _current_signal(session, config, now)
        no_signal_reason = (
            None if (open_position or current_signal)
            else _no_signal_reason(session, config, now, feed, weekend_closure_likely)
        )
        instruments.append(
            InstrumentLiveOut(
                instrument=config.instrument, weekend_closure_likely=weekend_closure_likely,
                feed=feed, quote=quote, current_signal=current_signal,
                no_signal_reason=no_signal_reason, open_position=open_position,
                daily=_daily_summary(session, config, now),
            )
        )
    return LiveOverviewOut(
        mode_banner=PAPER_BANNER, server_time_utc=now,
        israel_time=israel_now.strftime("%Y-%m-%d %H:%M:%S"),
        instruments=instruments,
        upcoming_macro_events=_upcoming_macro_events(session, now),
    )


class RiskLimitsOut(BaseModel):
    stop_pct_of_margin: Decimal
    take_profit_r: Decimal
    max_new_positions_per_day: int
    max_stops_per_day: int
    daily_loss_pause_ils: Decimal
    min_hold_minutes: int
    macro_blackout_minutes: int
    no_overnight_cutoff_local_time: str


class RiskCenterResponse(BaseModel):
    risk_limits: RiskLimitsOut
    instruments: list[InstrumentRiskState]


@router.get("/risk/center", response_model=RiskCenterResponse)
def risk_center(session: Annotated[Session, Depends(get_session)]) -> RiskCenterResponse:
    return RiskCenterResponse(
        risk_limits=RiskLimitsOut(
            stop_pct_of_margin=RISK_LIMITS.stop_pct_of_margin,
            take_profit_r=RISK_LIMITS.take_profit_r,
            max_new_positions_per_day=RISK_LIMITS.max_new_positions_per_day,
            max_stops_per_day=RISK_LIMITS.max_stops_per_day,
            daily_loss_pause_ils=RISK_LIMITS.daily_loss_pause_ils,
            min_hold_minutes=RISK_LIMITS.min_hold_minutes,
            macro_blackout_minutes=RISK_LIMITS.macro_blackout_minutes,
            no_overnight_cutoff_local_time=RISK_LIMITS.no_overnight_cutoff_local_time.isoformat(),
        ),
        instruments=[_instrument_state(session, config) for config in LIVE_INSTRUMENTS],
    )
