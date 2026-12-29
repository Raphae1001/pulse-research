"""Download and import Dukascopy M1 candles for one instrument.

Resumable & idempotent by construction:
- `candle_imports` is a per-(instrument, UTC day) ledger, checked before any
  network call — a day already recorded `ok` or `empty` is skipped outright.
- `M1` rows are written with `ON CONFLICT DO NOTHING`: a day that partially
  imported before being interrupted is simply completed, never duplicated.
- Each day commits on its own, so interrupting the run loses at most the
  day in flight, and `candle_imports` is what makes "re-run and it picks up
  where it stopped" true without any extra bookkeeping by the caller.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from pulse.db.models import Candle, CandleImport
from pulse.marketdata import dukascopy_client
from pulse.marketdata.dukascopy_codec import DecodeError, RawMinuteBar, decode_day
from pulse.marketdata.instruments import get_instrument
from pulse.timeutil import utcnow

log = logging.getLogger("pulse.marketdata.importer")

SOURCE = "dukascopy"
SOURCE_VERSION = "dukascopy_bi5_v1"
TIMEFRAME_M1 = "M1"

# `client` is opaque here: whatever the fetch function needs, in practice an
# `httpx.Client` (see `dukascopy_client.fetch_day`).
FetchDay = Callable[[object, str, date, dukascopy_client.Side], bytes]


@dataclass
class DayResult:
    status: str
    """"ok" (bars imported), "empty" (no data that day) or "error"."""

    bar_count: int
    error: str | None = None


@dataclass
class ImportSummary:
    days_ok: int = 0
    days_empty: int = 0
    days_error: int = 0
    days_skipped: int = 0
    bars_imported: int = 0


def _already_done(session: Session, instrument: str, day: date) -> bool:
    status = session.scalar(
        select(CandleImport.status).where(
            CandleImport.instrument == instrument, CandleImport.trading_day == day
        )
    )
    return status in ("ok", "empty")


def list_error_days(
    session: Session, instrument: str, start: date, end: date
) -> list[CandleImport]:
    """Days in `[start, end]` still recorded `error` -- gave up after
    repeated fetch failures, not a genuine holiday/weekend (those are
    `empty`). Each is retried automatically the next time `import_range`
    covers it, since `_already_done` only treats `ok`/`empty` as done.
    """
    return list(
        session.scalars(
            select(CandleImport)
            .where(
                CandleImport.instrument == instrument,
                CandleImport.status == "error",
                CandleImport.trading_day >= start,
                CandleImport.trading_day <= end,
            )
            .order_by(CandleImport.trading_day)
        )
    )


def _record_import(
    session: Session, instrument: str, day: date, result: DayResult, source_version: str
) -> None:
    stmt = insert(CandleImport).values(
        instrument=instrument,
        trading_day=day,
        status=result.status,
        bar_count=result.bar_count,
        error=result.error,
        source_version=source_version,
        fetched_at=utcnow(),
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[CandleImport.instrument, CandleImport.trading_day],
        set_={
            "status": stmt.excluded.status,
            "bar_count": stmt.excluded.bar_count,
            "error": stmt.excluded.error,
            "source_version": stmt.excluded.source_version,
            "fetched_at": stmt.excluded.fetched_at,
        },
    )
    session.execute(stmt)


def _merge_bid_ask(bid_bars: list[RawMinuteBar], ask_bars: list[RawMinuteBar]) -> list[dict]:
    """Pair up bid and ask bars by minute; a minute missing on either side
    (rare — a tick arriving a few ms either side of the day/minute boundary)
    is dropped rather than guessed at.
    """
    bid_by_ts = {b.ts: b for b in bid_bars}
    ask_by_ts = {a.ts: a for a in ask_bars}
    common = sorted(bid_by_ts.keys() & ask_by_ts.keys())

    rows = []
    for ts in common:
        bid, ask = bid_by_ts[ts], ask_by_ts[ts]
        rows.append(
            {
                "ts": ts,
                "open_bid": bid.open,
                "high_bid": bid.high,
                "low_bid": bid.low,
                "close_bid": bid.close,
                "open_ask": ask.open,
                "high_ask": ask.high,
                "low_ask": ask.low,
                "close_ask": ask.close,
                # Dukascopy reports tick volume separately per side; we keep
                # the average as a single liquidity proxy per bar.
                "volume": (bid.volume + ask.volume) / 2,
                "spread": ask.close - bid.close,
            }
        )
    return rows


def import_day(
    session: Session,
    client: object,
    instrument: str,
    day: date,
    *,
    source_version: str = SOURCE_VERSION,
    fetch: FetchDay = dukascopy_client.fetch_day,
) -> DayResult:
    spec = get_instrument(instrument)
    try:
        bid_raw = fetch(client, instrument, day, "BID")
        ask_raw = fetch(client, instrument, day, "ASK")
        bid_bars = decode_day(bid_raw, day, spec.decimals)
        ask_bars = decode_day(ask_raw, day, spec.decimals)
        rows = _merge_bid_ask(bid_bars, ask_bars)
    except dukascopy_client.DukascopyError:
        # Any HTTP-layer failure (429, 5xx, timeout, connection reset) is
        # left to the caller's retry policy instead of being recorded as a
        # permanent "error" for the day -- it's transient, not a data bug,
        # so the day must stay eligible for `_already_done` to say "no".
        raise
    except DecodeError as exc:
        result = DayResult(status="error", bar_count=0, error=str(exc))
        _record_import(session, instrument, day, result, source_version)
        session.commit()
        return result

    if rows:
        now = utcnow()
        stmt = insert(Candle).values(
            [
                {
                    **row,
                    "instrument": instrument,
                    "timeframe": TIMEFRAME_M1,
                    "source": SOURCE,
                    "source_version": source_version,
                    "ingested_at": now,
                }
                for row in rows
            ]
        )
        stmt = stmt.on_conflict_do_nothing(
            index_elements=[Candle.instrument, Candle.timeframe, Candle.ts]
        )
        session.execute(stmt)

    result = DayResult(status="ok" if rows else "empty", bar_count=len(rows))
    _record_import(session, instrument, day, result, source_version)
    session.commit()
    return result


def import_range(
    session: Session,
    client: object,
    instrument: str,
    start: date,
    end: date,
    *,
    source_version: str = SOURCE_VERSION,
    delay_seconds: float = dukascopy_client.DEFAULT_DELAY_SECONDS,
    fetch: FetchDay = dukascopy_client.fetch_day,
    skip_saturdays: bool = False,
    reverse: bool = False,
    on_fetch_failure: Callable[[date, Exception], bool] | None = None,
    on_day_imported: Callable[[date], None] | None = None,
) -> ImportSummary:
    """Import every day in `[start, end]` not already recorded.

    `reverse=True` walks from `end` down to `start` (most recent first)
    instead of the default oldest-first order; either way every day in
    the range is still covered exactly once.

    `on_fetch_failure(day, exc)`, if given, is called instead of raising
    when a day's fetch raises `dukascopy_client.DukascopyError` -- 429,
    5xx, timeout, connection reset, anything at the HTTP layer rather than
    a data problem. Returning a falsy value retries the same day (e.g.
    after pausing); returning a truthy value gives up on this day --
    recorded as "error" -- and moves on to the next one. With no
    callback, such a failure propagates to the caller.

    `on_day_imported(day)`, if given, is called only when a day is
    actually fetched successfully (status "ok" or "empty") -- not for a
    day skipped because it's already done or a skipped Saturday, and not
    for a day given up on after repeated failures. A caller can use this
    to track whether the feed itself is still working, as opposed to the
    backfill merely moving through the date range.
    """
    summary = ImportSummary()
    step = -timedelta(days=1) if reverse else timedelta(days=1)
    day = end if reverse else start

    while start <= day <= end:
        if skip_saturdays and day.isoweekday() == 6:
            summary.days_skipped += 1
            day += step
            continue

        if _already_done(session, instrument, day):
            summary.days_skipped += 1
            day += step
            continue

        try:
            result = import_day(
                session, client, instrument, day, source_version=source_version, fetch=fetch
            )
        except dukascopy_client.DukascopyError as exc:
            if on_fetch_failure is None:
                raise
            give_up = on_fetch_failure(day, exc)
            if not give_up:
                continue  # retry the same day
            result = DayResult(status="error", bar_count=0, error=str(exc))
            _record_import(session, instrument, day, result, source_version)
            session.commit()

        if result.status == "ok":
            summary.days_ok += 1
            summary.bars_imported += result.bar_count
            if on_day_imported is not None:
                on_day_imported(day)
        elif result.status == "empty":
            summary.days_empty += 1
            if on_day_imported is not None:
                on_day_imported(day)
        else:
            summary.days_error += 1
            log.error("import failed for %s %s: %s", instrument, day, result.error)

        day += step
        if delay_seconds:
            time.sleep(delay_seconds)

    return summary
