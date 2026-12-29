from datetime import UTC, date, timedelta
from datetime import datetime as real_datetime

import pytest

from pulse.marketdata import cli, dukascopy_client


def _fake_datetime_class(start: real_datetime):
    class _FakeDateTime:
        _now = start

        @classmethod
        def now(cls, tz=None):
            return cls._now

    return _FakeDateTime


def test_a_5xx_pauses_briefly_and_retries(monkeypatch):
    fake = _fake_datetime_class(real_datetime(2024, 1, 1, tzinfo=UTC))
    monkeypatch.setattr(cli, "datetime", fake)
    sleeps: list[float] = []
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: sleeps.append(seconds))

    on_fetch_failure, _on_day_imported = cli._make_backfill_handlers()
    give_up = on_fetch_failure(date(2024, 1, 1), dukascopy_client.DukascopyError("503"))

    assert give_up is False
    assert sleeps == [cli.FETCH_FAILURE_PAUSE_SECONDS]


def test_a_5xx_gives_up_on_the_day_after_max_retries(monkeypatch):
    fake = _fake_datetime_class(real_datetime(2024, 1, 1, tzinfo=UTC))
    monkeypatch.setattr(cli, "datetime", fake)
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: None)

    on_fetch_failure, _on_day_imported = cli._make_backfill_handlers()
    day = date(2024, 1, 1)
    results = [
        on_fetch_failure(day, dukascopy_client.DukascopyError("503"))
        for _ in range(cli.MAX_SAME_DAY_RETRIES + 1)
    ]

    assert results == [False] * cli.MAX_SAME_DAY_RETRIES + [True]


def test_a_different_day_resets_the_same_day_retry_count(monkeypatch):
    fake = _fake_datetime_class(real_datetime(2024, 1, 1, tzinfo=UTC))
    monkeypatch.setattr(cli, "datetime", fake)
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: None)

    on_fetch_failure, _on_day_imported = cli._make_backfill_handlers()
    for _ in range(cli.MAX_SAME_DAY_RETRIES):
        on_fetch_failure(date(2024, 1, 1), dukascopy_client.DukascopyError("503"))

    # A new day starts its own retry count from zero.
    give_up = on_fetch_failure(date(2024, 1, 2), dukascopy_client.DukascopyError("503"))
    assert give_up is False


def test_a_429_pauses_longer_and_never_gives_up_on_its_own(monkeypatch):
    fake = _fake_datetime_class(real_datetime(2024, 1, 1, tzinfo=UTC))
    monkeypatch.setattr(cli, "datetime", fake)
    sleeps: list[float] = []
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: sleeps.append(seconds))

    on_fetch_failure, _on_day_imported = cli._make_backfill_handlers()
    day = date(2024, 1, 1)
    results = [
        on_fetch_failure(day, dukascopy_client.RateLimited("429"))
        for _ in range(cli.MAX_SAME_DAY_RETRIES + 2)
    ]

    assert results == [False] * (cli.MAX_SAME_DAY_RETRIES + 2)
    assert sleeps == [cli.RATE_LIMIT_PAUSE_SECONDS] * (cli.MAX_SAME_DAY_RETRIES + 2)


def test_fetch_failure_aborts_once_stalled_past_the_limit(monkeypatch):
    fake = _fake_datetime_class(real_datetime(2024, 1, 1, tzinfo=UTC))
    monkeypatch.setattr(cli, "datetime", fake)
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: None)

    on_fetch_failure, _on_day_imported = cli._make_backfill_handlers()
    fake._now = real_datetime(2024, 1, 1, tzinfo=UTC) + timedelta(seconds=cli.MAX_STALL_SECONDS)

    with pytest.raises(cli.BackfillAborted):
        on_fetch_failure(date(2024, 1, 2), dukascopy_client.DukascopyError("503"))


def test_a_day_going_through_resets_the_stall_clock(monkeypatch):
    fake = _fake_datetime_class(real_datetime(2024, 1, 1, tzinfo=UTC))
    monkeypatch.setattr(cli, "datetime", fake)
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: None)

    on_fetch_failure, on_day_imported = cli._make_backfill_handlers()
    fake._now = real_datetime(2024, 1, 1, tzinfo=UTC) + timedelta(seconds=cli.MAX_STALL_SECONDS)
    on_day_imported(date(2024, 1, 1))

    # does not raise: the clock just reset
    on_fetch_failure(date(2024, 1, 2), dukascopy_client.DukascopyError("503"))
