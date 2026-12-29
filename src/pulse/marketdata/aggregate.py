"""Derive M5/M15/H1/H4/D1 candles from the imported M1 source.

Deterministic and idempotent: re-running for the same range recomputes the
same values from `M1` and writes them with `ON CONFLICT DO UPDATE`, so
aggregates never go stale after a backfill fills in more `M1` history
underneath them. Unlike `M1` import, this is pure recomputation — there is
nothing to resume, so it is not tracked in `candle_imports`.

A bucket with no `M1` bar in it (a gap, a weekend) produces no row at any
timeframe; we never fabricate a bar from nothing.

Ask prices and spread may be absent at M1 (histdata.com CSV sources are
bid-only, see `csv_importer.py`) -- a bucket whose M1 bars have no ask
simply aggregates to a `None` ask and spread, not a guessed value.
"""

import math
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from pulse.db.models import Candle
from pulse.marketdata.importer import SOURCE, TIMEFRAME_M1
from pulse.timeutil import utcnow

AGGREGATE_SOURCE_VERSION = "aggregated_from_m1_v1"

# Postgres caps a single statement at 65535 bound parameters; a Candle row
# has 15 columns, so this stays comfortably under that with room to spare.
_INSERT_BATCH_SIZE = 2000

# pandas resample rules. All anchor cleanly at 00:00 UTC because the Unix
# epoch itself is midnight UTC and every one of these periods divides a day.
_RULES: dict[str, str] = {
    "M5": "5min",
    "M15": "15min",
    "H1": "1h",
    "H4": "4h",
    "D1": "1D",
}

_BID_COLUMNS = ["open_bid", "high_bid", "low_bid", "close_bid"]
_ASK_COLUMNS = ["open_ask", "high_ask", "low_ask", "close_ask"]
_PRICE_COLUMNS = [*_BID_COLUMNS, *_ASK_COLUMNS]

_AGG = {
    "open_bid": "first",
    "high_bid": "max",
    "low_bid": "min",
    "close_bid": "last",
    "open_ask": "first",
    "high_ask": "max",
    "low_ask": "min",
    "close_ask": "last",
    "volume": "sum",
}


def _load_source(
    session: Session, instrument: str, source_timeframe: str, start: date, end: date
) -> pd.DataFrame:
    start_ts = datetime.combine(start, datetime.min.time())
    end_ts = datetime.combine(end + timedelta(days=1), datetime.min.time())
    rows = session.execute(
        select(
            Candle.ts,
            *[getattr(Candle, c) for c in _PRICE_COLUMNS],
            Candle.volume,
        )
        .where(
            Candle.instrument == instrument,
            Candle.timeframe == source_timeframe,
            Candle.ts >= start_ts,
            Candle.ts < end_ts,
        )
        .order_by(Candle.ts)
    ).all()

    columns = ["ts", *_PRICE_COLUMNS, "volume"]
    df = pd.DataFrame(rows, columns=columns)
    if df.empty:
        return df
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    for col in [*_PRICE_COLUMNS, "volume"]:
        # float(None) -> NaN here, not an error: Decimal/None columns
        # (a bid-only M1 source has no ask) convert cleanly either way.
        df[col] = df[col].astype(float)
    return df.set_index("ts")


def _round_or_none(value: float, digits: int) -> float | None:
    return None if math.isnan(value) else round(value, digits)


def aggregate_range(
    session: Session,
    instrument: str,
    start: date,
    end: date,
    timeframes: tuple[str, ...] = tuple(_RULES),
    source_timeframe: str = TIMEFRAME_M1,
) -> dict[str, int]:
    """Recompute the given derived timeframes for `[start, end]` (inclusive, UTC days).

    This always deletes any existing bar in range before writing the
    freshly computed ones, rather than only upserting the new bucket
    timestamps: if the underlying source data for a bucket was corrected
    (not just filled in) -- e.g. a timestamp fix that moves rows to a
    different bucket -- the old bucket's bar would otherwise never be
    removed and would sit there stale forever, silently wrong.

    `source_timeframe` defaults to M1 (the normal case: M5/M15/H1/H4/D1
    all derived from imported M1 history), but can be a coarser bar --
    e.g. H1 for an instrument whose only source is natively hourly
    (`pulse.marketdata.yahoo_importer`), deriving H4/D1 from that H1
    directly rather than needing M1 history that doesn't exist.

    Returns the number of bars written per timeframe.
    """
    start_ts = datetime.combine(start, datetime.min.time())
    end_ts = datetime.combine(end + timedelta(days=1), datetime.min.time())
    source = _load_source(session, instrument, source_timeframe, start, end)
    counts: dict[str, int] = {}

    now = utcnow()
    for timeframe in timeframes:
        session.execute(
            delete(Candle).where(
                Candle.instrument == instrument,
                Candle.timeframe == timeframe,
                Candle.ts >= start_ts,
                Candle.ts < end_ts,
            )
        )

        if source.empty:
            counts[timeframe] = 0
            continue

        resampled = source.resample(_RULES[timeframe], label="left", closed="left").agg(_AGG)
        resampled = resampled.dropna(subset=["open_bid"])
        resampled["spread"] = resampled["close_ask"] - resampled["close_bid"]

        rows = [
            {
                "instrument": instrument,
                "timeframe": timeframe,
                "ts": ts.to_pydatetime(),
                **{col: round(float(bar[col]), 5) for col in _BID_COLUMNS},
                **{col: _round_or_none(float(bar[col]), 5) for col in _ASK_COLUMNS},
                "volume": round(float(bar["volume"]), 6),
                "spread": _round_or_none(float(bar["spread"]), 5),
                "source": SOURCE,
                "source_version": AGGREGATE_SOURCE_VERSION,
                "ingested_at": now,
            }
            for ts, bar in resampled.iterrows()
        ]
        counts[timeframe] = len(rows)
        if not rows:
            continue

        update_cols = [
            *_PRICE_COLUMNS,
            "volume",
            "spread",
            "source",
            "source_version",
            "ingested_at",
        ]
        for i in range(0, len(rows), _INSERT_BATCH_SIZE):
            batch = rows[i : i + _INSERT_BATCH_SIZE]
            stmt = insert(Candle).values(batch)
            stmt = stmt.on_conflict_do_update(
                index_elements=[Candle.instrument, Candle.timeframe, Candle.ts],
                set_={c: getattr(stmt.excluded, c) for c in update_cols},
            )
            session.execute(stmt)

    session.commit()
    return counts
