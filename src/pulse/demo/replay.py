"""Replays historical M1 bars through the unchanged strategies and the
live engine's own risk gate and paper tracking, bar by bar.

    python -m pulse.demo.replay --data-dir /data/XAUUSD
"""

import argparse
import os
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pulse.auth.security import hash_password
from pulse.config import get_settings
from pulse.db.models import TradeRecord, User
from pulse.db.session import get_sessionmaker
from pulse.demo import config
from pulse.live import engine
from pulse.live.paper import update_open_trades
from pulse.marketdata.aggregate import aggregate_range
from pulse.marketdata.csv_importer import import_dataframe, read_histdata_zip
from pulse.strategy.cli import load_timeframe
from pulse.timeutil import freeze_clock, utcnow

BAR = timedelta(minutes=engine.BAR_MINUTES)


def require_demo_environment() -> None:
    """Refuses to run anywhere but against a demo database in demo mode."""
    settings = get_settings()
    database = settings.database_url.rsplit("/", 1)[-1]
    if settings.trading_mode != "demo" or "demo" not in database:
        raise SystemExit("refusing to run: needs PULSE_TRADING_MODE=demo and a *demo* database")


def load_bars(session: Session, data_dir: Path) -> None:
    df = read_histdata_zip(data_dir / config.DATA_FILE)
    df = df[(df.index >= config.DATA_START) & (df.index < config.AS_OF)]
    import_dataframe(session, config.INSTRUMENT, df)
    aggregate_range(
        session,
        config.INSTRUMENT,
        config.DATA_START.date(),
        config.AS_OF.date(),
        timeframes=(engine.TRIGGER_TF, engine.FILTER_TF),
    )
    session.commit()


def load_frames(session: Session):
    """(trigger mid, trigger spread, filter mid), closed bars only."""
    start, end = config.DATA_START.date(), config.AS_OF.date()
    trigger, spread = load_timeframe(session, config.INSTRUMENT, engine.TRIGGER_TF, start, end)
    filter_, _ = load_timeframe(session, config.INSTRUMENT, engine.FILTER_TF, start, end)
    trigger = trigger[trigger.index + BAR <= config.AS_OF]
    filter_ = filter_[filter_.index + timedelta(hours=1) <= config.AS_OF]
    return trigger, spread.reindex(trigger.index), filter_


def replay(session: Session, trigger, spread, filter_, *, start: datetime, end: datetime) -> None:
    """Same order as a live cycle for every bar: first resolve open paper
    trades against it, then risk-gate the signals that fired on it.

    No macro calendar is loaded (it needs a network source), so the
    macro-blackout rule has no events to act on.
    """
    by_ts: dict = {}
    for generator in engine.CORE_STRATEGY_GENERATORS.values():
        for candidate in generator(trigger, filter_):
            by_ts.setdefault(candidate.ts, []).append(candidate)

    window = trigger[(trigger.index >= start) & (trigger.index < end)]
    try:
        for ts, bar in window.iterrows():
            now = (ts + BAR).to_pydatetime()
            freeze_clock(now)
            update_open_trades(
                session,
                config.INSTRUMENT,
                ts,
                float(bar["high"]),
                float(bar["low"]),
                float(bar["close"]),
            )
            if ts in by_ts:
                engine._process_candidates(
                    session,
                    by_ts[ts],
                    trigger_mid=trigger,
                    trigger_spread=spread,
                    config=config.INSTRUMENT_CONFIG,
                    risk_limits=config.RISK_LIMITS,
                    macro_events=[],
                    now=now,
                )
    finally:
        freeze_clock(None)


def create_demo_user(session: Session) -> None:
    username = os.environ["DEMO_USERNAME"]
    if session.scalar(select(User).where(User.username == username)) is None:
        session.add(
            User(
                username=username,
                password_hash=hash_password(os.environ["DEMO_PASSWORD"]),
                totp_secret=os.environ["DEMO_TOTP_SECRET"],
                created_at=utcnow(),
            )
        )
        session.commit()


def main() -> None:
    parser = argparse.ArgumentParser(prog="pulse.demo.replay")
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    require_demo_environment()
    with get_sessionmaker()() as session:
        create_demo_user(session)
        if session.scalar(select(func.count(TradeRecord.id))):
            print("demo already replayed")
            return
        load_bars(session, args.data_dir)
        trigger, spread, filter_ = load_frames(session)
        replay(session, trigger, spread, filter_, start=config.REPLAY_START, end=config.AS_OF)
        print(f"replayed up to {config.AS_OF.isoformat()}")


if __name__ == "__main__":
    main()
