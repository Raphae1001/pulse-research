from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from pulse.db.models import Candle
from pulse.marketdata.aggregate import aggregate_range
from pulse.timeutil import utcnow

INSTRUMENT = "XAUUSD"
DAY = date(2024, 1, 2)


def _insert_m1(session, start: datetime, count: int, *, open_price: float, step: float) -> None:
    now = utcnow()
    rows = []
    for i in range(count):
        price = open_price + i * step
        ts = start + timedelta(minutes=i)
        rows.append(
            {
                "instrument": INSTRUMENT,
                "timeframe": "M1",
                "ts": ts,
                "open_bid": Decimal(str(round(price, 3))),
                "high_bid": Decimal(str(round(price + 0.5, 3))),
                "low_bid": Decimal(str(round(price - 0.5, 3))),
                "close_bid": Decimal(str(round(price + 0.1, 3))),
                "open_ask": Decimal(str(round(price + 0.3, 3))),
                "high_ask": Decimal(str(round(price + 0.8, 3))),
                "low_ask": Decimal(str(round(price - 0.2, 3))),
                "close_ask": Decimal(str(round(price + 0.4, 3))),
                "volume": Decimal("1.0"),
                "spread": Decimal("0.300"),
                "source": "dukascopy",
                "source_version": "test",
                "ingested_at": now,
            }
        )
    for i in range(0, len(rows), 2000):
        session.execute(insert(Candle).values(rows[i : i + 2000]))
    session.commit()


def _insert_h1(session, start: datetime, count: int, *, open_price: float, step: float) -> None:
    """A Yahoo-style H1 source: bid-only (no ask), like yahoo_importer."""
    now = utcnow()
    rows = []
    for i in range(count):
        price = open_price + i * step
        ts = start + timedelta(hours=i)
        rows.append(
            {
                "instrument": "WTIUSD",
                "timeframe": "H1",
                "ts": ts,
                "open_bid": Decimal(str(round(price, 3))),
                "high_bid": Decimal(str(round(price + 0.5, 3))),
                "low_bid": Decimal(str(round(price - 0.5, 3))),
                "close_bid": Decimal(str(round(price + 0.1, 3))),
                "open_ask": None,
                "high_ask": None,
                "low_ask": None,
                "close_ask": None,
                "volume": Decimal("0"),
                "spread": None,
                "source": "yahoo_h1",
                "source_version": "test",
                "ingested_at": now,
            }
        )
    session.execute(insert(Candle).values(rows))
    session.commit()


def test_aggregate_derives_h4_from_h1_source_when_no_m1_exists(session):
    start = datetime(2024, 1, 2, 0, 0, tzinfo=UTC)
    _insert_h1(session, start, count=8, open_price=70.0, step=0.1)

    counts = aggregate_range(
        session, "WTIUSD", DAY, DAY, timeframes=("H4",), source_timeframe="H1"
    )

    assert counts["H4"] == 2  # [00:00,04:00) and [04:00,08:00)
    bar = session.scalar(
        select(Candle).where(
            Candle.instrument == "WTIUSD", Candle.timeframe == "H4", Candle.ts == start
        )
    )
    assert bar is not None
    assert bar.open_bid == Decimal("70.000")
    assert bar.high_bid == Decimal("70.800")  # max high across the 4 H1 bars
    assert bar.close_ask is None  # no ask in the H1 source -> none derived either
    assert bar.spread is None


def test_aggregate_m5_from_six_m1_bars(session):
    start = datetime(2024, 1, 2, 10, 0, tzinfo=UTC)
    _insert_m1(session, start, count=10, open_price=2000.0, step=1.0)

    counts = aggregate_range(session, INSTRUMENT, DAY, DAY, timeframes=("M5",))
    assert counts["M5"] == 2  # [10:00,10:05) and [10:05,10:10)

    bar = session.scalar(
        select(Candle).where(
            Candle.instrument == INSTRUMENT, Candle.timeframe == "M5", Candle.ts == start
        )
    )
    assert bar is not None
    # open = first M1's open_bid, high = max of the five high_bid values, etc.
    assert bar.open_bid == Decimal("2000.000")
    assert bar.high_bid == Decimal("2004.500")
    assert bar.low_bid == Decimal("1999.500")
    assert bar.close_bid == Decimal("2004.100")
    assert bar.spread == bar.close_ask - bar.close_bid


def test_aggregate_is_idempotent_and_recomputes_on_rerun(session):
    start = datetime(2024, 1, 2, 10, 0, tzinfo=UTC)
    _insert_m1(session, start, count=5, open_price=2000.0, step=1.0)
    aggregate_range(session, INSTRUMENT, DAY, DAY, timeframes=("M5",))

    first = session.scalar(
        select(Candle).where(
            Candle.instrument == INSTRUMENT, Candle.timeframe == "M5", Candle.ts == start
        )
    )
    first_high = first.high_bid

    # Backfill a correction into one of the M1 bars already in the bucket, then re-aggregate.
    session.execute(
        insert(Candle)
        .values(
            instrument=INSTRUMENT,
            timeframe="M1",
            ts=start + timedelta(minutes=1),
            open_bid=Decimal("2000"),
            high_bid=Decimal("9999"),
            low_bid=Decimal("1999"),
            close_bid=Decimal("2000"),
            open_ask=Decimal("2000"),
            high_ask=Decimal("9999"),
            low_ask=Decimal("1999"),
            close_ask=Decimal("2000"),
            volume=Decimal("1"),
            spread=Decimal("0"),
            source="dukascopy",
            source_version="test",
            ingested_at=utcnow(),
        )
        .on_conflict_do_update(
            index_elements=["instrument", "timeframe", "ts"], set_={"high_bid": Decimal("9999")}
        )
    )
    session.commit()

    aggregate_range(session, INSTRUMENT, DAY, DAY, timeframes=("M5",))
    rows = session.scalars(
        select(Candle).where(
            Candle.instrument == INSTRUMENT, Candle.timeframe == "M5", Candle.ts == start
        )
    ).all()
    assert len(rows) == 1  # updated in place, not duplicated
    assert rows[0].high_bid == Decimal("9999.000")
    assert rows[0].high_bid != first_high


def test_aggregate_produces_no_bar_for_empty_range(session):
    counts = aggregate_range(session, INSTRUMENT, DAY, DAY, timeframes=("M5", "H1"))
    assert counts == {"M5": 0, "H1": 0}


def _insert_bid_only_m1(session, start: datetime, count: int, *, open_price: float) -> None:
    now = utcnow()
    rows = [
        {
            "instrument": INSTRUMENT,
            "timeframe": "M1",
            "ts": start + timedelta(minutes=i),
            "open_bid": Decimal(str(round(open_price + i, 3))),
            "high_bid": Decimal(str(round(open_price + i + 0.5, 3))),
            "low_bid": Decimal(str(round(open_price + i - 0.5, 3))),
            "close_bid": Decimal(str(round(open_price + i + 0.1, 3))),
            "open_ask": None,
            "high_ask": None,
            "low_ask": None,
            "close_ask": None,
            "volume": Decimal("0"),
            "spread": None,
            "source": "histdata_csv",
            "source_version": "test",
            "ingested_at": now,
        }
        for i in range(count)
    ]
    session.execute(insert(Candle).values(rows))
    session.commit()


def test_aggregate_batches_inserts_past_the_postgres_parameter_limit(session):
    start = datetime(2024, 1, 2, 0, 0, tzinfo=UTC)
    # 10,050 M1 minutes -> 2,010 M5 bars: spans two insert batches.
    _insert_m1(session, start, count=10050, open_price=2000.0, step=0.001)

    counts = aggregate_range(
        session, INSTRUMENT, date(2024, 1, 2), date(2024, 1, 9), timeframes=("M5",)
    )

    assert counts["M5"] == 2010
    bar_count = session.scalar(
        select(Candle.ts).where(Candle.instrument == INSTRUMENT, Candle.timeframe == "M5").limit(1)
    )
    assert bar_count is not None


def test_aggregate_removes_a_stale_bar_whose_m1_moved_to_a_different_bucket(session):
    """If the underlying M1 timestamp for a bar is corrected (not just
    filled in -- e.g. a timezone fix like the histdata.com DST bug),
    the old bucket must not keep a stale bar around forever just
    because its own timestamp no longer has any M1 data under it.
    """
    old_start = datetime(2024, 1, 2, 10, 0, tzinfo=UTC)
    _insert_m1(session, old_start, count=5, open_price=2000.0, step=1.0)
    aggregate_range(session, INSTRUMENT, DAY, DAY, timeframes=("M5",))

    stale = session.scalar(
        select(Candle).where(
            Candle.instrument == INSTRUMENT, Candle.timeframe == "M5", Candle.ts == old_start
        )
    )
    assert stale is not None  # sanity check: the first aggregate run did write it

    # "Fix" the M1 data: move it an hour later, as a DST correction would.
    session.execute(
        delete(Candle).where(Candle.instrument == INSTRUMENT, Candle.timeframe == "M1")
    )
    session.commit()
    new_start = old_start + timedelta(hours=1)
    _insert_m1(session, new_start, count=5, open_price=2000.0, step=1.0)

    aggregate_range(session, INSTRUMENT, DAY, DAY, timeframes=("M5",))

    stale_after = session.scalar(
        select(Candle).where(
            Candle.instrument == INSTRUMENT, Candle.timeframe == "M5", Candle.ts == old_start
        )
    )
    fresh = session.scalar(
        select(Candle).where(
            Candle.instrument == INSTRUMENT, Candle.timeframe == "M5", Candle.ts == new_start
        )
    )
    assert stale_after is None  # the old bucket's bar must be gone, not orphaned
    assert fresh is not None


def test_aggregate_a_bid_only_bucket_produces_a_null_ask_and_spread(session):
    start = datetime(2024, 1, 2, 10, 0, tzinfo=UTC)
    _insert_bid_only_m1(session, start, count=5, open_price=2000.0)

    aggregate_range(session, INSTRUMENT, DAY, DAY, timeframes=("M5",))

    bar = session.scalar(
        select(Candle).where(
            Candle.instrument == INSTRUMENT, Candle.timeframe == "M5", Candle.ts == start
        )
    )
    assert bar is not None
    assert bar.open_bid == Decimal("2000.000")  # bid side aggregates normally
    assert bar.close_ask is None
    assert bar.spread is None
