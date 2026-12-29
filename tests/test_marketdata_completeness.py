from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy.dialects.postgresql import insert

from pulse.db.models import Candle
from pulse.marketdata.completeness import incomplete_mask, m1_bar_counts, min_complete_count
from pulse.timeutil import utcnow

INSTRUMENT = "XAUUSD"
DAY = date(2024, 1, 2)


def _insert_m1(session, ts: datetime) -> None:
    session.execute(
        insert(Candle).values(
            instrument=INSTRUMENT,
            timeframe="M1",
            ts=ts,
            open_bid=Decimal("2000"),
            high_bid=Decimal("2000"),
            low_bid=Decimal("2000"),
            close_bid=Decimal("2000"),
            open_ask=Decimal("2000"),
            high_ask=Decimal("2000"),
            low_ask=Decimal("2000"),
            close_ask=Decimal("2000"),
            volume=Decimal("1"),
            spread=Decimal("0"),
            source="dukascopy",
            source_version="test",
            ingested_at=utcnow(),
        )
    )


def test_min_complete_count_thresholds():
    assert min_complete_count("M5") == 4  # >= 4/5
    assert min_complete_count("M15") == 12  # >= 12/15


def test_m1_bar_counts_and_incomplete_mask_flag_a_short_bucket(session):
    start = datetime(2024, 1, 2, 10, 0, tzinfo=UTC)
    # First M5 bucket [10:00,10:05): only 3 of 5 minutes present -> incomplete.
    for i in (0, 1, 2):
        _insert_m1(session, start + timedelta(minutes=i))
    # Second M5 bucket [10:05,10:10): all 5 minutes present -> complete.
    for i in range(5, 10):
        _insert_m1(session, start + timedelta(minutes=i))
    session.commit()

    counts = m1_bar_counts(session, INSTRUMENT, "M5", DAY, DAY)
    mask = incomplete_mask(counts, "M5")

    assert counts.loc[start] == 3
    assert counts.loc[start + timedelta(minutes=5)] == 5
    assert mask.loc[start] is True or bool(mask.loc[start]) is True
    assert bool(mask.loc[start + timedelta(minutes=5)]) is False
