from datetime import date

import pytest

from pulse.marketdata import dukascopy_client


class _FakeResponse:
    def __init__(self, status_code, content=b""):
        self.status_code = status_code
        self.content = content

    def raise_for_status(self):
        pass


class _FakeClient:
    def __init__(self, responses):
        self._responses = iter(responses)
        self.calls = 0

    def get(self, url):
        self.calls += 1
        return next(self._responses)


def test_fetch_day_returns_empty_bytes_on_404():
    client = _FakeClient([_FakeResponse(404)])
    result = dukascopy_client.fetch_day(client, "XAUUSD", date(2024, 1, 2), "BID", max_retries=1)
    assert result == b""


def test_fetch_day_returns_content_on_200():
    client = _FakeClient([_FakeResponse(200, content=b"abc")])
    result = dukascopy_client.fetch_day(client, "XAUUSD", date(2024, 1, 2), "BID", max_retries=1)
    assert result == b"abc"


def test_fetch_day_raises_rate_limited_on_429_with_no_internal_retry():
    client = _FakeClient([_FakeResponse(429)])
    with pytest.raises(dukascopy_client.RateLimited):
        dukascopy_client.fetch_day(client, "XAUUSD", date(2024, 1, 2), "BID", max_retries=1)
    assert client.calls == 1  # no internal backoff loop when max_retries=1


def test_fetch_day_raises_plain_error_on_500_not_rate_limited():
    client = _FakeClient([_FakeResponse(500)])
    with pytest.raises(dukascopy_client.DukascopyError) as exc_info:
        dukascopy_client.fetch_day(client, "XAUUSD", date(2024, 1, 2), "BID", max_retries=1)
    assert not isinstance(exc_info.value, dukascopy_client.RateLimited)


def test_fetch_day_recovers_after_429_within_internal_retries(monkeypatch):
    monkeypatch.setattr(dukascopy_client.time, "sleep", lambda _seconds: None)
    client = _FakeClient([_FakeResponse(429), _FakeResponse(200, content=b"ok")])
    result = dukascopy_client.fetch_day(client, "XAUUSD", date(2024, 1, 2), "BID", max_retries=2)
    assert result == b"ok"
