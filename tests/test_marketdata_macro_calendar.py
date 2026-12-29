import json
from datetime import UTC, date, datetime

import httpx
import pytest
from sqlalchemy import select

from pulse.db.models import MacroEvent
from pulse.marketdata.macro_calendar import (
    fetch_fomc_decision_dates,
    fetch_fred_release_dates,
    import_fomc_events,
    import_fred_events,
    load_macro_events,
)

# A trimmed but structurally real fragment of federalreserve.gov's
# fomccalendars.htm: one meeting with a statement already published
# (2024-01-31), one spanning a month boundary (2023-02-01 decision,
# shown as "Jan/Feb 31-1" in the visible text but unambiguous from the
# URL), and one future meeting with no statement link yet (must be
# skipped, never guessed at).
_FOMC_HTML_FIXTURE = """
<div class="row fomc-meeting">
  <div class="fomc-meeting__month"><strong>January</strong></div>
  <div class="fomc-meeting__date">30-31</div>
  <div><a href="/monetarypolicy/files/monetary20240131a1.pdf">PDF</a> |
  <a href="/newsevents/pressreleases/monetary20240131a.htm">HTML</a></div>
</div>
<div class="row fomc-meeting">
  <div class="fomc-meeting__month"><strong>Jan/Feb</strong></div>
  <div class="fomc-meeting__date">31-1</div>
  <div><a href="/newsevents/pressreleases/monetary20230201a.htm">HTML</a></div>
</div>
<div class="row fomc-meeting">
  <div class="fomc-meeting__month"><strong>December</strong></div>
  <div class="fomc-meeting__date">8-9*</div>
</div>
"""


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_fomc_decision_dates_parses_the_statement_links_only():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=_FOMC_HTML_FIXTURE)

    dates = fetch_fomc_decision_dates(_mock_client(handler))

    assert dates == [date(2023, 2, 1), date(2024, 1, 31)]  # sorted; no-statement meeting skipped


def test_import_fomc_events_converts_to_utc_respecting_dst(session):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=_FOMC_HTML_FIXTURE)

    count = import_fomc_events(session, client=_mock_client(handler))
    assert count == 2

    rows = sorted(session.scalars(select(MacroEvent.occurred_at)).all())
    # 2024-01-31 14:00 EST (winter, UTC-5) -> 19:00 UTC.
    assert rows[1] == datetime(2024, 1, 31, 19, 0, tzinfo=UTC)
    # 2023-02-01 14:00 EST (winter, UTC-5) -> 19:00 UTC.
    assert rows[0] == datetime(2023, 2, 1, 19, 0, tzinfo=UTC)


def test_import_fomc_events_is_idempotent(session):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=_FOMC_HTML_FIXTURE)

    import_fomc_events(session, client=_mock_client(handler))
    import_fomc_events(session, client=_mock_client(handler))

    rows = session.scalars(select(MacroEvent)).all()
    assert len(rows) == 2  # not duplicated


def test_fetch_fred_release_dates_parses_the_json_payload():
    payload = {"release_dates": [{"date": "2026-07-02"}, {"date": "2026-08-01"}]}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["release_id"] == "50"
        assert request.url.params["api_key"] == "test-key"
        return httpx.Response(200, content=json.dumps(payload))

    dates = fetch_fred_release_dates(
        50, start=date(2026, 1, 1), end=date(2026, 12, 31), api_key="test-key",
        client=_mock_client(handler),
    )
    assert dates == [date(2026, 7, 2), date(2026, 8, 1)]


def test_import_fred_events_converts_to_utc_respecting_dst(session):
    payload = {"release_dates": [{"date": "2026-07-02"}]}  # summer -> EDT

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(payload))

    count = import_fred_events(
        session, "NFP", start=date(2026, 1, 1), end=date(2026, 12, 31), api_key="k",
        client=_mock_client(handler),
    )
    assert count == 1

    row = session.scalar(select(MacroEvent))
    assert row.event_type == "NFP"
    # 2026-07-02 08:30 EDT (summer, UTC-4) -> 12:30 UTC.
    assert row.occurred_at == datetime(2026, 7, 2, 12, 30, tzinfo=UTC)


def test_fetch_fred_release_dates_never_leaks_the_api_key_on_an_http_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="bad request")

    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        fetch_fred_release_dates(
            50, start=date(2026, 1, 1), end=date(2026, 12, 31), api_key="super-secret-key",
            client=_mock_client(handler),
        )
    assert "super-secret-key" not in str(exc_info.value)


def test_import_fred_events_rejects_an_unknown_event_type(session):
    with pytest.raises(ValueError, match="unknown FRED event_type"):
        import_fred_events(
            session, "NOT_A_REAL_TYPE", start=date(2026, 1, 1), end=date(2026, 1, 2), api_key="k"
        )


def test_load_macro_events_returns_a_flat_utc_timestamp_list(session):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=_FOMC_HTML_FIXTURE)

    import_fomc_events(session, client=_mock_client(handler))

    events = load_macro_events(session, date(2023, 1, 1), date(2024, 12, 31))
    assert events == sorted(events)
    assert len(events) == 2
    assert all(ts.tzinfo is not None for ts in events)
