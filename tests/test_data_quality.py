from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.dialects.postgresql import insert

from pulse.db.models import Candle
from pulse.marketdata.quality import build_missing_breakdown, build_report
from pulse.timeutil import utcnow

INSTRUMENT = "XAUUSD"
# Monday 2024-01-01 through Sunday 2024-01-07: one full week, so we know
# exactly how many weekday minutes to expect and can carve out a gap.
START = date(2024, 1, 1)
END = date(2024, 1, 7)


def _insert_minute(session, ts: datetime, spread: str) -> None:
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
            close_ask=Decimal("2000") + Decimal(spread),
            volume=Decimal("1"),
            spread=Decimal(spread),
            source="dukascopy",
            source_version="test",
            ingested_at=utcnow(),
        )
    )


def test_report_counts_missing_minutes_excluding_weekends_and_finds_gaps(session):
    monday = datetime(2024, 1, 1, 0, 0, tzinfo=UTC)
    # Fill the whole working week (Mon-Fri) except one 10-minute gap on Monday.
    for i in range(5 * 24 * 60):
        ts = monday + timedelta(minutes=i)
        if 600 <= i < 610:
            continue
        _insert_minute(session, ts, spread="0.300")
    session.commit()

    report = build_report(session, INSTRUMENT, START, END, top_gaps=5)

    # 5 weekdays (Mon-Fri) * 1440 minutes; Saturday/Sunday are excluded, not missing.
    assert report.expected_minutes == 5 * 24 * 60
    assert report.present_minutes == 5 * 24 * 60 - 10
    assert report.missing_pct > 0

    assert report.longest_gaps[0].minutes == 10
    assert report.longest_gaps[0].start == monday + timedelta(minutes=600)


def test_report_computes_median_spread_by_utc_hour(session):
    hour0 = datetime(2024, 1, 1, 0, 0, tzinfo=UTC)
    _insert_minute(session, hour0, spread="0.200")
    _insert_minute(session, hour0 + timedelta(minutes=1), spread="0.400")
    hour1 = datetime(2024, 1, 1, 1, 0, tzinfo=UTC)
    _insert_minute(session, hour1, spread="1.000")
    session.commit()

    report = build_report(session, INSTRUMENT, START, START, top_gaps=1)

    assert report.median_spread_by_utc_hour[0] == 0.3
    assert report.median_spread_by_utc_hour[1] == 1.0


def test_report_with_no_data_has_full_missing_pct(session):
    report = build_report(session, INSTRUMENT, START, START)
    assert report.present_minutes == 0
    assert report.missing_pct == 100.0
    assert report.median_spread_by_utc_hour == {}
    md = report.to_markdown()
    assert "100.000%" in md


def test_missing_breakdown_splits_by_source_year_and_hour(session):
    monday = datetime(2024, 1, 1, 0, 0, tzinfo=UTC)
    _insert_minute(session, monday, spread="0.300")  # dukascopy, hour 0
    _insert_bid_only_minute(session, monday + timedelta(hours=1))  # csv, hour 1
    # hour 2 left entirely missing
    session.commit()

    breakdown = build_missing_breakdown(session, INSTRUMENT, START, START)

    row = breakdown.by_year[0]
    assert row.year == 2024
    assert row.present_dukascopy == 1
    assert row.present_csv == 1
    assert row.missing == row.expected - 2

    # Only one minute of each 60-minute hour was inserted at hours 0 and 1;
    # hour 2 has none at all.
    assert breakdown.missing_pct_by_utc_hour[0] == pytest.approx(59 / 60 * 100)
    assert breakdown.missing_pct_by_utc_hour[1] == pytest.approx(59 / 60 * 100)
    assert breakdown.missing_pct_by_utc_hour[2] == 100.0
    assert "Missing minutes by year and source" in breakdown.to_markdown()


def _insert_bid_only_minute(session, ts: datetime) -> None:
    session.execute(
        insert(Candle).values(
            instrument=INSTRUMENT,
            timeframe="M1",
            ts=ts,
            open_bid=Decimal("2000"),
            high_bid=Decimal("2000"),
            low_bid=Decimal("2000"),
            close_bid=Decimal("2000"),
            open_ask=None,
            high_ask=None,
            low_ask=None,
            close_ask=None,
            volume=Decimal("0"),
            spread=None,
            source="histdata_csv",
            source_version="test",
            ingested_at=utcnow(),
        )
    )


def test_report_excludes_unobserved_spread_from_the_median_but_counts_it_as_present(session):
    hour0 = datetime(2024, 1, 1, 0, 0, tzinfo=UTC)
    _insert_minute(session, hour0, spread="0.300")
    _insert_bid_only_minute(session, hour0 + timedelta(minutes=1))  # no spread, bid-only
    session.commit()

    report = build_report(session, INSTRUMENT, START, START, top_gaps=1)

    assert report.present_minutes == 2  # both bars count toward coverage
    assert report.median_spread_by_utc_hour[0] == 0.3  # unaffected by the unobserved one
    assert report.spread_observed_pct == 50.0
