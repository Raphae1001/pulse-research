"""Live M1 import from Capital.com (`pulse.marketdata.capital_com`) --
the live engine's primary feed since 2026-11-15, replacing Yahoo's
~10-minute-delayed one. Yahoo stays wired as a fallback -- whenever
Capital.com is unreachable, or an instrument has no epic configured
yet -- surfaced to the UI as "PAPER retardé" (`pulse.live.engine`).

Unlike Yahoo's OHLC (bid-only, see `yahoo_importer.py`), Capital.com's
own price history gives a real bid AND ask for every OHLC point -- the
first live feed PULSE has with an honestly observed spread, not one
synthesized by the cost model.
"""

import logging
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from pulse.db.models import Candle
from pulse.marketdata.capital_com import CapitalComClient
from pulse.timeutil import utcnow

log = logging.getLogger("pulse.marketdata.capital_com_importer")

LIVE_SOURCE = "capital_com_live_m1"
LIVE_SOURCE_VERSION = "capital_com_prices_api_v1"
TIMEFRAME_M1 = "M1"
# Capital.com's own cap on `max` is 1000; this only needs enough to
# catch up a missed poll or two at a ~20s cycle, not a full backfill.
RECENT_POINTS = 60

_INSERT_BATCH_SIZE = 2000


def _price(value) -> Decimal:
    return Decimal(str(round(float(value), 5)))


def _parse_snapshot_time(raw: str) -> datetime:
    # Capital.com's snapshotTimeUTC has no "Z"/offset suffix -- it's
    # already UTC by construction (the field name says so).
    return datetime.fromisoformat(raw).replace(tzinfo=UTC)


def _rows_from_prices(prices: list[dict], *, instrument: str) -> list[dict]:
    now = utcnow()
    rows = []
    for p in prices:
        close_bid = _price(p["closePrice"]["bid"])
        close_ask = _price(p["closePrice"]["ask"])
        rows.append(
            {
                "instrument": instrument,
                "timeframe": TIMEFRAME_M1,
                "ts": _parse_snapshot_time(p["snapshotTimeUTC"]),
                "open_bid": _price(p["openPrice"]["bid"]),
                "high_bid": _price(p["highPrice"]["bid"]),
                "low_bid": _price(p["lowPrice"]["bid"]),
                "close_bid": close_bid,
                "open_ask": _price(p["openPrice"]["ask"]),
                "high_ask": _price(p["highPrice"]["ask"]),
                "low_ask": _price(p["lowPrice"]["ask"]),
                "close_ask": close_ask,
                "volume": Decimal(str(p["lastTradedVolume"]))
                if p.get("lastTradedVolume") is not None
                else Decimal("0"),
                "spread": close_ask - close_bid,
                "source": LIVE_SOURCE,
                "source_version": LIVE_SOURCE_VERSION,
                "ingested_at": now,
            }
        )
    return rows


def _insert_rows(session: Session, rows: list[dict]) -> None:
    for i in range(0, len(rows), _INSERT_BATCH_SIZE):
        batch = rows[i : i + _INSERT_BATCH_SIZE]
        stmt = insert(Candle).values(batch)
        stmt = stmt.on_conflict_do_nothing(
            index_elements=[Candle.instrument, Candle.timeframe, Candle.ts]
        )
        session.execute(stmt)


def import_m1_live(
    session: Session, instrument: str, epic: str, *, client: CapitalComClient
) -> int:
    """Polled every cycle by the live engine, same idempotent
    ON CONFLICT DO NOTHING convention as `yahoo_importer.import_m1_live`
    -- a missed poll or restart just catches up on the next call.
    """
    prices = client.get_recent_prices(epic, resolution="MINUTE", max_points=RECENT_POINTS)
    if not prices:
        return 0
    rows = _rows_from_prices(prices, instrument=instrument)
    _insert_rows(session, rows)
    session.commit()
    return len(rows)
