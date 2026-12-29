from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from pulse.db.models import Candle, CandleImport
from pulse.marketdata import dukascopy_client, importer
from pulse.marketdata.dukascopy_codec import DecodeError
from tests.support.bi5 import OHLC, make_bi5

INSTRUMENT = "XAUUSD"
DAY = date(2024, 1, 2)
WEEKEND_DAY = date(2024, 1, 6)  # Saturday


def _fake_fetch(bid_bars, ask_bars):
    bid_raw = make_bi5(bid_bars, decimals=3) if bid_bars else b""
    ask_raw = make_bi5(ask_bars, decimals=3) if ask_bars else b""

    def fetch(client, instrument, day, side):
        assert instrument == INSTRUMENT
        if day == WEEKEND_DAY:
            return b""
        return bid_raw if side == "BID" else ask_raw

    return fetch


def _bars(offset_price: float = 0.0):
    return [
        OHLC(
            second_of_day=0,
            open=2062.1 + offset_price,
            high=2063.5 + offset_price,
            low=2061.9 + offset_price,
            close=2063.0 + offset_price,
        ),
        OHLC(
            second_of_day=60,
            open=2063.0 + offset_price,
            high=2064.2 + offset_price,
            low=2062.8 + offset_price,
            close=2063.9 + offset_price,
        ),
    ]


def test_import_day_merges_bid_ask_and_computes_spread(session):
    bid_bars = _bars()
    ask_bars = _bars(offset_price=0.3)  # ask always 0.3 above bid here
    fetch = _fake_fetch(bid_bars, ask_bars)

    result = importer.import_day(session, client=None, instrument=INSTRUMENT, day=DAY, fetch=fetch)

    assert result.status == "ok"
    assert result.bar_count == 2

    rows = session.scalars(
        select(Candle)
        .where(Candle.instrument == INSTRUMENT, Candle.timeframe == "M1")
        .order_by(Candle.ts)
    ).all()
    assert len(rows) == 2
    assert rows[0].close_bid == Decimal("2063.000")
    assert rows[0].close_ask == Decimal("2063.300")
    assert rows[0].spread == Decimal("0.300")

    log_row = session.get(CandleImport, {"instrument": INSTRUMENT, "trading_day": DAY})
    assert log_row.status == "ok"
    assert log_row.bar_count == 2


def test_import_day_is_idempotent(session):
    bid_bars, ask_bars = _bars(), _bars(offset_price=0.3)
    fetch = _fake_fetch(bid_bars, ask_bars)

    importer.import_day(session, client=None, instrument=INSTRUMENT, day=DAY, fetch=fetch)
    importer.import_day(session, client=None, instrument=INSTRUMENT, day=DAY, fetch=fetch)

    rows = session.scalars(
        select(Candle).where(Candle.instrument == INSTRUMENT, Candle.timeframe == "M1")
    ).all()
    assert len(rows) == 2  # not duplicated


def test_import_day_with_no_data_is_marked_empty(session):
    fetch = _fake_fetch([], [])

    result = importer.import_day(
        session, client=None, instrument=INSTRUMENT, day=WEEKEND_DAY, fetch=fetch
    )

    assert result.status == "empty"
    assert result.bar_count == 0
    log_row = session.get(CandleImport, {"instrument": INSTRUMENT, "trading_day": WEEKEND_DAY})
    assert log_row.status == "empty"


def test_import_day_records_error_without_raising(session):
    def failing_fetch(client, instrument, day, side):
        raise DecodeError("boom")

    result = importer.import_day(
        session, client=None, instrument=INSTRUMENT, day=DAY, fetch=failing_fetch
    )

    assert result.status == "error"
    assert "boom" in result.error
    log_row = session.get(CandleImport, {"instrument": INSTRUMENT, "trading_day": DAY})
    assert log_row.status == "error"


@pytest.mark.parametrize(
    "exc", [dukascopy_client.DukascopyError("503"), dukascopy_client.RateLimited("429")]
)
def test_import_day_reraises_http_errors_without_recording(session, exc):
    def failing_fetch(client, instrument, day, side):
        raise exc

    with pytest.raises(dukascopy_client.DukascopyError):
        importer.import_day(
            session, client=None, instrument=INSTRUMENT, day=DAY, fetch=failing_fetch
        )

    assert session.get(CandleImport, {"instrument": INSTRUMENT, "trading_day": DAY}) is None


@pytest.mark.parametrize(
    "exc", [dukascopy_client.DukascopyError("503"), dukascopy_client.RateLimited("429")]
)
def test_import_range_pauses_and_retries_same_day_on_fetch_failure(session, exc):
    bid_bars, ask_bars = _bars(), _bars(offset_price=0.3)
    base_fetch = _fake_fetch(bid_bars, ask_bars)
    failed_once = {"done": False}

    def flaky_fetch(client, instrument, day, side):
        if day == DAY and side == "BID" and not failed_once["done"]:
            failed_once["done"] = True
            raise exc
        return base_fetch(client, instrument, day, side)

    pauses: list[date] = []
    summary = importer.import_range(
        session,
        client=None,
        instrument=INSTRUMENT,
        start=DAY,
        end=DAY,
        delay_seconds=0,
        fetch=flaky_fetch,
        on_fetch_failure=lambda day, exc: pauses.append(day),
    )

    assert pauses == [DAY]
    assert summary.days_ok == 1
    assert summary.days_error == 0


def test_import_range_gives_up_on_a_day_when_the_handler_says_so(session):
    def always_failing_fetch(client, instrument, day, side):
        raise dukascopy_client.DukascopyError("503")

    attempts: list[date] = []

    def give_up_immediately(day: date, exc: Exception) -> bool:
        attempts.append(day)
        return True

    summary = importer.import_range(
        session,
        client=None,
        instrument=INSTRUMENT,
        start=DAY,
        end=DAY,
        delay_seconds=0,
        fetch=always_failing_fetch,
        on_fetch_failure=give_up_immediately,
    )

    assert attempts == [DAY]  # asked exactly once, not retried after giving up
    assert summary.days_error == 1
    assert summary.days_ok == 0
    log_row = session.get(CandleImport, {"instrument": INSTRUMENT, "trading_day": DAY})
    assert log_row.status == "error"


def test_import_range_without_handler_reraises_http_errors(session):
    def failing_fetch(client, instrument, day, side):
        raise dukascopy_client.DukascopyError("503")

    with pytest.raises(dukascopy_client.DukascopyError):
        importer.import_range(
            session,
            client=None,
            instrument=INSTRUMENT,
            start=DAY,
            end=DAY,
            delay_seconds=0,
            fetch=failing_fetch,
        )


def test_import_range_skip_saturdays_never_calls_fetch(session):
    def failing_on_saturday_fetch(client, instrument, day, side):
        assert day != WEEKEND_DAY
        return b""

    summary = importer.import_range(
        session,
        client=None,
        instrument=INSTRUMENT,
        start=WEEKEND_DAY,
        end=WEEKEND_DAY,
        delay_seconds=0,
        fetch=failing_on_saturday_fetch,
        skip_saturdays=True,
    )

    assert summary.days_skipped == 1
    assert session.get(CandleImport, {"instrument": INSTRUMENT, "trading_day": WEEKEND_DAY}) is None


def test_import_range_skips_days_already_done(session):
    calls: list[date] = []
    bid_bars, ask_bars = _bars(), _bars(offset_price=0.3)
    base_fetch = _fake_fetch(bid_bars, ask_bars)

    def counting_fetch(client, instrument, day, side):
        calls.append(day)
        return base_fetch(client, instrument, day, side)

    summary = importer.import_range(
        session,
        client=None,
        instrument=INSTRUMENT,
        start=date(2024, 1, 2),
        end=date(2024, 1, 3),
        delay_seconds=0,
        fetch=counting_fetch,
    )
    assert summary.days_ok == 2
    first_pass_calls = len(calls)

    # Re-running the same range must not hit the fetcher again.
    summary2 = importer.import_range(
        session,
        client=None,
        instrument=INSTRUMENT,
        start=date(2024, 1, 2),
        end=date(2024, 1, 3),
        delay_seconds=0,
        fetch=counting_fetch,
    )
    assert summary2.days_skipped == 2
    assert summary2.days_ok == 0
    assert len(calls) == first_pass_calls


def test_import_range_reverse_walks_from_end_to_start(session):
    bid_bars, ask_bars = _bars(), _bars(offset_price=0.3)
    base_fetch = _fake_fetch(bid_bars, ask_bars)
    order: list[date] = []

    def recording_fetch(client, instrument, day, side):
        if side == "BID":
            order.append(day)
        return base_fetch(client, instrument, day, side)

    start, end = date(2024, 1, 2), date(2024, 1, 4)
    summary = importer.import_range(
        session,
        client=None,
        instrument=INSTRUMENT,
        start=start,
        end=end,
        delay_seconds=0,
        fetch=recording_fetch,
        reverse=True,
    )

    assert order == [end, date(2024, 1, 3), start]
    assert summary.days_ok == 3


def test_import_range_on_day_imported_fires_once_per_day_not_on_retry(session):
    bid_bars, ask_bars = _bars(), _bars(offset_price=0.3)
    base_fetch = _fake_fetch(bid_bars, ask_bars)
    failed_once = {"done": False}

    def flaky_fetch(client, instrument, day, side):
        if day == DAY and side == "BID" and not failed_once["done"]:
            failed_once["done"] = True
            raise dukascopy_client.DukascopyError("503")
        return base_fetch(client, instrument, day, side)

    advanced: list[date] = []
    summary = importer.import_range(
        session,
        client=None,
        instrument=INSTRUMENT,
        start=DAY,
        end=DAY,
        delay_seconds=0,
        fetch=flaky_fetch,
        on_fetch_failure=lambda day, exc: False,
        on_day_imported=advanced.append,
    )

    assert advanced == [DAY]  # exactly once, despite the retry
    assert summary.days_ok == 1


def test_import_range_on_day_imported_does_not_fire_for_a_day_given_up_on(session):
    def always_failing_fetch(client, instrument, day, side):
        raise dukascopy_client.DukascopyError("503")

    imported: list[date] = []
    summary = importer.import_range(
        session,
        client=None,
        instrument=INSTRUMENT,
        start=DAY,
        end=DAY,
        delay_seconds=0,
        fetch=always_failing_fetch,
        on_fetch_failure=lambda day, exc: True,
        on_day_imported=imported.append,
    )

    assert imported == []
    assert summary.days_error == 1


def test_list_error_days_returns_only_error_status_days_in_range(session):
    bid_bars, ask_bars = _bars(), _bars(offset_price=0.3)
    ok_fetch = _fake_fetch(bid_bars, ask_bars)
    error_day = date(2024, 1, 3)

    def fetch(client, instrument, day, side):
        if day == error_day:
            raise DecodeError("boom")
        return ok_fetch(client, instrument, day, side)

    importer.import_range(
        session,
        client=None,
        instrument=INSTRUMENT,
        start=date(2024, 1, 2),
        end=date(2024, 1, 4),
        delay_seconds=0,
        fetch=fetch,
    )

    rows = importer.list_error_days(session, INSTRUMENT, date(2024, 1, 1), date(2024, 1, 10))

    assert [row.trading_day for row in rows] == [error_day]
    assert "boom" in rows[0].error
