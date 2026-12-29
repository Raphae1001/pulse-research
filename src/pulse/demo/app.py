"""API of the demo stack: a separate application, never mounted by
`pulse.api.main`. It reuses the real password + TOTP login, and adds a
login helper (demo credentials only) and one read-only overview of the
replayed day.
"""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal
from typing import Annotated
from zoneinfo import ZoneInfo

import pyotp
from fastapi import Depends, FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from pulse.api import auth_routes
from pulse.auth.dependencies import get_current_user
from pulse.db.models import SignalState, TradeRecord
from pulse.db.session import get_session
from pulse.demo import config
from pulse.demo.explain import explain_signal
from pulse.demo.replay import BAR, load_frames, require_demo_environment
from pulse.live import risk_state
from pulse.risk.sizing import size_position
from pulse.timeutil import freeze_clock


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    require_demo_environment()
    freeze_clock(config.AS_OF)
    yield
    freeze_clock(None)


app = FastAPI(title="PULSE demo", lifespan=_lifespan)
app.include_router(auth_routes.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "mode": "demo"}


@app.get("/demo/login-hint")
def login_hint() -> dict[str, str]:
    """Hands out the throwaway demo login so it works out of the box."""
    return {
        "username": os.environ["DEMO_USERNAME"],
        "password": os.environ["DEMO_PASSWORD"],
        "totp_code": pyotp.TOTP(os.environ["DEMO_TOTP_SECRET"]).now(),
    }


def _money(value: Decimal) -> float:
    return float(round(value, 2))


def _signal(row: TradeRecord) -> dict:
    """Levels and amounts, from the row the engine wrote and the same
    sizing function the risk engine uses.

    The engine stamps a trade with the opening time of its signal bar and
    of its exit bar. On screen, `ts` is when the signal bar closed, which
    is when the signal is known and the entry made; the exit happened
    somewhere between `exit_from` and `exit_to`.
    """
    size = size_position(
        risk_limits=config.RISK_LIMITS,
        broker_config=config.BROKER_CONFIG,
        price_usd=row.entry_price,
        usd_to_ils=config.COST_MODEL.usd_to_ils,
    )
    sign = 1 if row.direction == "long" else -1
    stop = row.entry_price - sign * row.stop_distance
    target = row.entry_price + sign * row.stop_distance * row.take_profit_r
    risk = size.size_oz * row.stop_distance
    return {
        "id": row.id,
        "ts": row.ts + BAR,
        "strategy": row.strategy,
        "direction": row.direction,
        "entry": _money(row.entry_price),
        "stop_loss": _money(stop),
        "take_profit": _money(target),
        "stop_distance": _money(row.stop_distance),
        "size_oz": float(size.size_oz),
        "risk": _money(risk),
        "reward": _money(risk * row.take_profit_r),
        "accepted": row.signal_state in SignalState.TAKEN,
        "rejection_reason": row.rejection_reason,
        "status": row.status,
        "outcome": row.outcome,
        "exit_from": row.exit_ts,
        "exit_to": None if row.exit_ts is None else row.exit_ts + BAR,
        "exit_price": None if row.exit_price is None else _money(row.exit_price),
        "r_gross": None if row.r_multiple_gross is None else float(row.r_multiple_gross),
    }


def _market_close(now: datetime) -> datetime:
    """The broker's daily close on the replayed day, in UTC."""
    hours = config.BROKER_CONFIG.trading_hours
    close = hours.close_local_time
    local = now.astimezone(ZoneInfo(hours.timezone))
    return local.replace(hour=close.hour, minute=close.minute).astimezone(now.tzinfo)


def build_overview(session: Session, now: datetime) -> dict:
    trigger, _, filter_ = load_frames(session)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    rows = session.scalars(
        select(TradeRecord)
        .where(
            TradeRecord.ts >= day_start,
            TradeRecord.ts < now,
            # A signal on the very last bar has no entry price and no verdict yet.
            TradeRecord.status != "pending",
        )
        .order_by(TradeRecord.ts, TradeRecord.id)
    ).all()
    signals = [_signal(row) for row in rows]

    accepted = [s for s in signals if s["accepted"]]
    rejected = [s for s in signals if not s["accepted"]]
    featured = None
    taken = [row for row in rows if row.signal_state in SignalState.TAKEN]
    if taken:
        last = taken[-1]
        featured = _signal(last) | {
            "conditions": [
                condition.__dict__
                for condition in explain_signal(
                    last.strategy, last.direction, last.ts, trigger, filter_
                )
            ]
        }
    featured_rejection = next(
        (s for s in rejected if s["rejection_reason"] == "daily_loss_paused"),
        rejected[0] if rejected else None,
    )

    limits = config.RISK_LIMITS
    state_args = (session, config.INSTRUMENT, now, "UTC")
    money_args = {
        "risk_limits": limits,
        "broker_config": config.BROKER_CONFIG,
        "cost_model": config.COST_MODEL,
    }
    last_price = Decimal(str(trigger["close"].iloc[-1]))
    size = size_position(
        risk_limits=limits,
        broker_config=config.BROKER_CONFIG,
        price_usd=last_price,
        usd_to_ils=config.COST_MODEL.usd_to_ils,
    )
    today = trigger[trigger.index >= day_start]
    return {
        "as_of": now,
        "instrument": config.INSTRUMENT,
        "currency": config.CURRENCY,
        "last_price": _money(last_price),
        "data_source": "one-minute bid prices from HistData.com",
        "replay_start": config.REPLAY_START,
        "prices": [
            {
                "ts": ts + BAR,  # when the bar closed
                "close": round(float(bar["close"]), 2),
                "high": round(float(bar["high"]), 2),
                "low": round(float(bar["low"]), 2),
            }
            for ts, bar in today.iterrows()
        ],
        "day": {
            "candidates": len(signals),
            "accepted": len(accepted),
            "rejected": len(rejected),
            "stops": risk_state.stops_today_count(*state_args),
            "pnl_gross": _money(risk_state.daily_pnl_ils_today(*state_args, **money_args)),
            "paused": risk_state.is_daily_paused(*state_args, **money_args),
            "open_position": risk_state.has_open_position(session, config.INSTRUMENT),
            "rejections": {
                reason: sum(s["rejection_reason"] == reason for s in rejected)
                for reason in sorted({s["rejection_reason"] for s in rejected})
            },
        },
        "limits": {
            "stop_pct_of_margin": float(limits.stop_pct_of_margin),
            "margin_pct": float(config.BROKER_CONFIG.leverage.initial_margin_pct),
            "take_profit_r": float(limits.take_profit_r),
            "max_positions_per_day": limits.max_new_positions_per_day,
            "max_stops_per_day": limits.max_stops_per_day,
            "daily_loss_limit": float(limits.daily_loss_pause_ils),
            "min_hold_minutes": limits.min_hold_minutes,
            "no_overnight_cutoff": limits.no_overnight_cutoff_local_time.strftime("%H:%M"),
            "market_close": _market_close(now).strftime("%H:%M"),
            "size_oz": float(size.size_oz),
            "stop_distance": _money(size.stop_distance_usd),
            "risk_per_trade": _money(size.risk_usd),
        },
        "featured_signal": featured,
        "featured_rejection": featured_rejection,
        "signals": signals,
    }


@app.get("/demo/overview", dependencies=[Depends(get_current_user)])
def overview(session: Annotated[Session, Depends(get_session)]) -> dict:
    return build_overview(session, config.AS_OF)
