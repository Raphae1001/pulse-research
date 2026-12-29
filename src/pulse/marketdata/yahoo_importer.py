"""WTI historical H1 import via Yahoo Finance's public chart API (free,
no key). Used because histdata.com has had a persistent, reproducible
block on WTIUSD downloads beyond its 2023 file, and Dukascopy's HTTP
feed has been unreachable (429) for days -- this is a third,
independent source, not a replacement for the other two.

Yahoo's chart API is natively hourly at best for intraday data (no M5/
M15), so this feeds `candles` directly at H1 (source "yahoo_h1"), not
through the usual M1-then-aggregate pipeline. H4/D1 are derived from
this H1 afterwards with
`pulse.marketdata.aggregate.aggregate_range(..., source_timeframe="H1")`.

No bid/ask: Yahoo's OHLC isn't labeled bid or ask, so it's stored
bid-only (ask=None, spread=None, "not observed") -- the same honest
convention `csv_importer.py` uses for histdata.com's bid-only export.
"""

import logging
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
import pandas as pd
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from pulse.db.models import Candle
from pulse.timeutil import utcnow

log = logging.getLogger("pulse.marketdata.yahoo")

SOURCE = "yahoo_h1"
SOURCE_VERSION = "yahoo_chart_api_v1"
TIMEFRAME_H1 = "H1"

LIVE_SOURCE = "yahoo_live_m1"
LIVE_SOURCE_VERSION = "yahoo_chart_api_live_v1"
TIMEFRAME_M1 = "M1"

CHART_API_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
USER_AGENT = "pulse-marketdata-importer/0.1 (personal research tool; no credentials sent)"

# Yahoo's own stated limit for interval=1h, confirmed 2026-11-12 via
# their own error message on an over-range request: "The requested
# range must be within the last 730 days."
MAX_H1_LOOKBACK_DAYS = 729

_INSERT_BATCH_SIZE = 2000


def _fetch_chart(
    symbol: str, *, interval: str, period1: int, period2: int, client: httpx.Client | None = None
) -> pd.DataFrame:
    owns_client = client is None
    client = client or httpx.Client(timeout=30.0, headers={"User-Agent": USER_AGENT})
    try:
        response = client.get(
            CHART_API_URL.format(symbol=symbol),
            params={"interval": interval, "period1": period1, "period2": period2},
        )
        response.raise_for_status()
        payload = response.json()
    finally:
        if owns_client:
            client.close()

    error = payload["chart"].get("error")
    if error:
        raise ValueError(f"Yahoo chart API error for {symbol}: {error}")

    result = payload["chart"]["result"]
    if not result:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    result = result[0]
    quote = result["indicators"]["quote"][0]
    df = pd.DataFrame(
        {
            "ts": pd.to_datetime(result["timestamp"], unit="s", utc=True),
            "open": quote["open"],
            "high": quote["high"],
            "low": quote["low"],
            "close": quote["close"],
            "volume": quote["volume"],
        }
    ).set_index("ts")
    # Yahoo marks a bar with nulls when nothing traded in it -- dropped,
    # never fabricated.
    return df.dropna(subset=["open", "high", "low", "close"])


def fetch_h1(
    symbol: str, start: date, end: date, *, client: httpx.Client | None = None
) -> pd.DataFrame:
    """Hourly OHLCV for `symbol` (a Yahoo ticker, e.g. "CL=F" for WTI
    crude) in `[start, end]`, clipped to Yahoo's real 730-day limit for
    hourly data rather than silently requesting past it and failing the
    whole call.
    """
    today = datetime.now(UTC).date()
    earliest_allowed = today - timedelta(days=MAX_H1_LOOKBACK_DAYS)
    effective_start = max(start, earliest_allowed)
    if effective_start > start:
        log.warning(
            "requested start %s predates Yahoo's %d-day H1 lookback limit -- using %s instead",
            start, MAX_H1_LOOKBACK_DAYS, effective_start,
        )

    period1 = int(datetime.combine(effective_start, datetime.min.time(), tzinfo=UTC).timestamp())
    period2 = int(
        datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=UTC).timestamp()
    )
    return _fetch_chart(symbol, interval="1h", period1=period1, period2=period2, client=client)


def fetch_m1_today(symbol: str, *, client: httpx.Client | None = None) -> pd.DataFrame:
    """The last ~24h of 1-minute OHLCV for `symbol` -- for live
    polling, not historical backfill (Yahoo only keeps a short window
    of 1m data; `range=1d` is the point, not a limitation to work
    around).
    """
    now = datetime.now(UTC)
    period1 = int((now - timedelta(days=1)).timestamp())
    period2 = int(now.timestamp())
    return _fetch_chart(symbol, interval="1m", period1=period1, period2=period2, client=client)


def _rows_from_df(df: pd.DataFrame, *, instrument: str, timeframe: str, source: str,
                   source_version: str) -> list[dict]:
    now = utcnow()
    return [
        {
            "instrument": instrument,
            "timeframe": timeframe,
            "ts": ts.to_pydatetime(),
            "open_bid": Decimal(str(round(float(row["open"]), 5))),
            "high_bid": Decimal(str(round(float(row["high"]), 5))),
            "low_bid": Decimal(str(round(float(row["low"]), 5))),
            "close_bid": Decimal(str(round(float(row["close"]), 5))),
            "open_ask": None,
            "high_ask": None,
            "low_ask": None,
            "close_ask": None,
            "volume": Decimal(str(round(float(row["volume"]), 6)))
            if pd.notna(row["volume"])
            else Decimal("0"),
            "spread": None,
            "source": source,
            "source_version": source_version,
            "ingested_at": now,
        }
        for ts, row in df.iterrows()
    ]


def _insert_rows(session: Session, rows: list[dict]) -> None:
    for i in range(0, len(rows), _INSERT_BATCH_SIZE):
        batch = rows[i : i + _INSERT_BATCH_SIZE]
        stmt = insert(Candle).values(batch)
        stmt = stmt.on_conflict_do_nothing(
            index_elements=[Candle.instrument, Candle.timeframe, Candle.ts]
        )
        session.execute(stmt)


def import_h1(
    session: Session,
    instrument: str,
    symbol: str,
    start: date,
    end: date,
    *,
    client: httpx.Client | None = None,
) -> int:
    df = fetch_h1(symbol, start, end, client=client)
    if df.empty:
        return 0
    rows = _rows_from_df(
        df, instrument=instrument, timeframe=TIMEFRAME_H1,
        source=SOURCE, source_version=SOURCE_VERSION,
    )
    _insert_rows(session, rows)
    session.commit()
    return len(rows)


def import_m1_live(
    session: Session, instrument: str, symbol: str, *, client: httpx.Client | None = None
) -> int:
    """Polled every 10-30s by the live engine (no WebSocket in V1).
    Lands in the same `candles` table as historical M1 (source
    "yahoo_live_m1", distinct from the CSV/Dukascopy sources) --
    `ON CONFLICT DO NOTHING` makes re-polling the same ~24h window
    idempotent, so a missed poll or a restart just catches up on the
    next call rather than needing separate resume logic.
    """
    df = fetch_m1_today(symbol, client=client)
    if df.empty:
        return 0
    rows = _rows_from_df(
        df, instrument=instrument, timeframe=TIMEFRAME_M1,
        source=LIVE_SOURCE, source_version=LIVE_SOURCE_VERSION,
    )
    _insert_rows(session, rows)
    session.commit()
    return len(rows)
