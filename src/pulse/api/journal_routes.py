"""Trading Journal: fills made by hand at a broker, entered by hand --
`mode="manual"` rows in the same `trades` table as paper/backtest, kept
apart by `mode` (`pulse.db.models.TradeRecord`'s own docstring).

`stop_distance`/`take_profit_r`/`min_hold_until_ts`/`max_hold_until_ts`
exist on `TradeRecord` for the triple-barrier mechanics paper/backtest
rows need; a manual entry has none of that (the user already knows
what happened), so they're set to inert defaults (the real stop the
user traded with, for R-multiple bookkeeping; the hold-until fields
equal to `ts`, since nothing here is "pending" the way a live paper
trade is) rather than left null, since the column itself is NOT NULL.
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from pulse.audit import JOURNAL_TRADE_CLOSED, JOURNAL_TRADE_CREATED, log_event
from pulse.auth.dependencies import get_current_user
from pulse.db.models import SignalState, TradeRecord
from pulse.db.session import get_session
from pulse.timeutil import utcnow

router = APIRouter(prefix="/journal", tags=["journal"], dependencies=[Depends(get_current_user)])

MANUAL_MODE = "manual"
MANUAL_STRATEGY = "manual"
MANUAL_REASON = "manual entry (Trading Journal)"
DEFAULT_TAKE_PROFIT_R = Decimal("2.0")


class JournalTradeOut(BaseModel):
    id: int
    instrument: str
    direction: str
    ts: datetime
    real_entry_price: Decimal | None
    stop_distance: Decimal
    status: str
    exit_ts: datetime | None
    real_exit_price: Decimal | None
    r_multiple_gross: Decimal | None
    notes: str | None

    model_config = {"from_attributes": True}


class JournalTradeCreate(BaseModel):
    instrument: str
    direction: Literal["long", "short"]
    ts: datetime
    real_entry_price: Decimal
    stop_distance: Decimal
    take_profit_r: Decimal = DEFAULT_TAKE_PROFIT_R
    notes: str | None = None


class JournalTradeClose(BaseModel):
    exit_ts: datetime
    real_exit_price: Decimal
    notes: str | None = None


@router.get("/trades", response_model=list[JournalTradeOut])
def list_journal_trades(
    session: Annotated[Session, Depends(get_session)], instrument: str | None = None
) -> list[TradeRecord]:
    query = select(TradeRecord).where(TradeRecord.mode == MANUAL_MODE)
    if instrument:
        query = query.where(TradeRecord.instrument == instrument)
    query = query.order_by(TradeRecord.ts.desc())
    return list(session.scalars(query).all())


@router.post(
    "/trades", response_model=JournalTradeOut, status_code=status.HTTP_201_CREATED
)
def create_journal_trade(
    body: JournalTradeCreate, session: Annotated[Session, Depends(get_session)]
) -> TradeRecord:
    if body.stop_distance <= 0:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "stop_distance must be positive"
        )
    row = TradeRecord(
        mode=MANUAL_MODE,
        instrument=body.instrument,
        strategy=MANUAL_STRATEGY,
        direction=body.direction,
        ts=body.ts,
        entry_price=body.real_entry_price,
        stop_distance=body.stop_distance,
        take_profit_r=body.take_profit_r,
        min_hold_until_ts=body.ts,
        max_hold_until_ts=body.ts,
        signal_state=SignalState.BUY if body.direction == "long" else SignalState.SELL,
        rejection_reason=None,
        reason=MANUAL_REASON,
        status="open",
        real_entry_price=body.real_entry_price,
        notes=body.notes,
        created_at=utcnow(),
    )
    session.add(row)
    session.flush()
    log_event(
        session, JOURNAL_TRADE_CREATED,
        {"trade_id": row.id, "instrument": row.instrument, "direction": row.direction},
    )
    session.commit()
    return row


def _get_open_manual_trade(session: Session, trade_id: int) -> TradeRecord:
    trade = session.get(TradeRecord, trade_id)
    if trade is None or trade.mode != MANUAL_MODE:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "journal trade not found")
    if trade.status == "closed":
        raise HTTPException(status.HTTP_409_CONFLICT, "journal trade is already closed")
    return trade


@router.patch("/trades/{trade_id}/close", response_model=JournalTradeOut)
def close_journal_trade(
    trade_id: int, body: JournalTradeClose, session: Annotated[Session, Depends(get_session)]
) -> TradeRecord:
    trade = _get_open_manual_trade(session, trade_id)

    move = (
        body.real_exit_price - trade.real_entry_price
        if trade.direction == "long"
        else trade.real_entry_price - body.real_exit_price
    )
    trade.r_multiple_gross = (move / trade.stop_distance).quantize(Decimal("0.0001"))
    trade.status = "closed"
    trade.exit_ts = body.exit_ts
    trade.real_exit_price = body.real_exit_price
    if body.notes is not None:
        trade.notes = body.notes
    log_event(
        session, JOURNAL_TRADE_CLOSED,
        {"trade_id": trade.id, "r_multiple_gross": str(trade.r_multiple_gross)},
    )
    session.commit()
    return trade
