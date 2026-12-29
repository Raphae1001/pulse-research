import json
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from pulse.db.models import Candle
from pulse.marketdata.yahoo_importer import (
    LIVE_SOURCE,
    MAX_H1_LOOKBACK_DAYS,
    SOURCE,
    fetch_h1,
    fetch_m1_today,
    import_h1,
    import_m1_live,
)

INSTRUMENT = "WTIUSD"


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _chart_payload(timestamps, opens, highs, lows, closes, volumes) -> dict:
    return {
        "chart": {
            "result": [
                {
                    "timestamp": timestamps,
                    "indicators": {
                        "quote": [
                            {"open": opens, "high": highs, "low": lows, "close": closes,
                             "volume": volumes}
                        ]
                    },
                }
            ],
            "error": None,
        }
    }


def test_fetch_h1_parses_the_chart_payload():
    ts0 = int(datetime(2026, 1, 1, 10, 0, tzinfo=UTC).timestamp())
    ts1 = int(datetime(2026, 1, 1, 11, 0, tzinfo=UTC).timestamp())
    payload = _chart_payload([ts0, ts1], [70.1, 70.5], [70.9, 70.8], [69.8, 70.2],
                              [70.5, 70.3], [1000, 1200])

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["interval"] == "1h"
        return httpx.Response(200, content=json.dumps(payload))

    df = fetch_h1("CL=F", date(2026, 1, 1), date(2026, 1, 1), client=_mock_client(handler))

    assert len(df) == 2
    assert df.index[0] == datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    assert df["close"].iloc[0] == 70.5


def test_fetch_h1_drops_null_bars_instead_of_fabricating():
    ts0 = int(datetime(2026, 1, 1, 10, 0, tzinfo=UTC).timestamp())
    ts1 = int(datetime(2026, 1, 1, 11, 0, tzinfo=UTC).timestamp())
    payload = _chart_payload([ts0, ts1], [70.1, None], [70.9, None], [69.8, None],
                              [70.5, None], [1000, None])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(payload))

    df = fetch_h1("CL=F", date(2026, 1, 1), date(2026, 1, 1), client=_mock_client(handler))
    assert len(df) == 1


def test_fetch_h1_raises_on_a_chart_api_error():
    payload = {"chart": {"result": None, "error": {"code": "x", "description": "bad range"}}}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(payload))

    with pytest.raises(ValueError, match="bad range"):
        fetch_h1("CL=F", date(2026, 1, 1), date(2026, 1, 1), client=_mock_client(handler))


def test_fetch_h1_clips_the_start_to_the_730_day_limit():
    too_early = date(2020, 1, 1)
    seen_period1 = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_period1["value"] = int(request.url.params["period1"])
        return httpx.Response(200, content=json.dumps(_chart_payload([], [], [], [], [], [])))

    fetch_h1("CL=F", too_early, date(2026, 11, 12), client=_mock_client(handler))

    earliest_allowed = datetime.now(UTC).date() - timedelta(days=MAX_H1_LOOKBACK_DAYS)
    expected = int(datetime.combine(earliest_allowed, datetime.min.time(), tzinfo=UTC).timestamp())
    assert seen_period1["value"] == expected


def test_import_h1_stores_bid_only_with_null_ask_and_spread(session):
    ts0 = int(datetime(2026, 1, 1, 10, 0, tzinfo=UTC).timestamp())
    payload = _chart_payload([ts0], [70.1], [70.9], [69.8], [70.5], [1000])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(payload))

    count = import_h1(
        session, INSTRUMENT, "CL=F", date(2026, 1, 1), date(2026, 1, 1),
        client=_mock_client(handler),
    )

    assert count == 1
    row = session.scalar(
        select(Candle).where(Candle.instrument == INSTRUMENT, Candle.timeframe == "H1")
    )
    assert row is not None
    assert row.source == SOURCE
    assert row.close_bid == pytest.approx(70.5)
    assert row.close_ask is None
    assert row.spread is None


def test_import_h1_is_idempotent(session):
    ts0 = int(datetime(2026, 1, 1, 10, 0, tzinfo=UTC).timestamp())
    payload = _chart_payload([ts0], [70.1], [70.9], [69.8], [70.5], [1000])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(payload))

    import_h1(
        session, INSTRUMENT, "CL=F", date(2026, 1, 1), date(2026, 1, 1),
        client=_mock_client(handler),
    )
    import_h1(
        session, INSTRUMENT, "CL=F", date(2026, 1, 1), date(2026, 1, 1),
        client=_mock_client(handler),
    )

    rows = session.scalars(
        select(Candle).where(Candle.instrument == INSTRUMENT, Candle.timeframe == "H1")
    ).all()
    assert len(rows) == 1


def test_fetch_m1_today_uses_a_1m_interval_and_a_recent_window():
    seen_params = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_params.update(request.url.params)
        return httpx.Response(200, content=json.dumps(_chart_payload([], [], [], [], [], [])))

    fetch_m1_today("GC=F", client=_mock_client(handler))

    assert seen_params["interval"] == "1m"
    span_seconds = int(seen_params["period2"]) - int(seen_params["period1"])
    assert span_seconds == pytest.approx(86400, abs=5)  # ~1 day


def test_import_m1_live_stores_bid_only_at_m1_with_the_live_source(session):
    ts0 = int(datetime(2026, 1, 1, 10, 0, tzinfo=UTC).timestamp())
    payload = _chart_payload([ts0], [70.1], [70.9], [69.8], [70.5], [1000])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(payload))

    count = import_m1_live(session, INSTRUMENT, "CL=F", client=_mock_client(handler))

    assert count == 1
    row = session.scalar(
        select(Candle).where(Candle.instrument == INSTRUMENT, Candle.timeframe == "M1")
    )
    assert row.source == LIVE_SOURCE
    assert row.close_ask is None


def test_import_m1_live_is_idempotent(session):
    ts0 = int(datetime(2026, 1, 1, 10, 0, tzinfo=UTC).timestamp())
    payload = _chart_payload([ts0], [70.1], [70.9], [69.8], [70.5], [1000])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(payload))

    import_m1_live(session, INSTRUMENT, "CL=F", client=_mock_client(handler))
    import_m1_live(session, INSTRUMENT, "CL=F", client=_mock_client(handler))

    rows = session.scalars(
        select(Candle).where(Candle.instrument == INSTRUMENT, Candle.timeframe == "M1")
    ).all()
    assert len(rows) == 1
