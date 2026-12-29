from sqlalchemy import select

from pulse.db.models import Candle
from pulse.marketdata.capital_com_importer import LIVE_SOURCE, import_m1_live

INSTRUMENT = "XAUUSD"


def _price_point(
    snapshot_time_utc: str, *, bid: float, ask: float, volume: int | None = 10
) -> dict:
    return {
        "snapshotTimeUTC": snapshot_time_utc,
        "openPrice": {"bid": bid, "ask": ask},
        "highPrice": {"bid": bid + 0.5, "ask": ask + 0.5},
        "lowPrice": {"bid": bid - 0.5, "ask": ask - 0.5},
        "closePrice": {"bid": bid + 0.1, "ask": ask + 0.1},
        "lastTradedVolume": volume,
    }


class _StubClient:
    def __init__(self, prices: list[dict]):
        self._prices = prices
        self.calls: list[tuple[str, str, int]] = []

    def get_recent_prices(self, epic: str, *, resolution: str, max_points: int) -> list[dict]:
        self.calls.append((epic, resolution, max_points))
        return self._prices


def test_import_m1_live_stores_a_real_bid_and_ask(session):
    client = _StubClient([_price_point("2026-11-13T23:58:00", bid=3883.0, ask=3885.0)])

    count = import_m1_live(session, INSTRUMENT, "GOLD", client=client)

    assert count == 1
    row = session.scalar(
        select(Candle).where(Candle.instrument == INSTRUMENT, Candle.timeframe == "M1")
    )
    assert row.source == LIVE_SOURCE
    assert row.close_bid == row.close_ask - row.spread
    assert row.close_ask is not None  # a real observed ask, unlike Yahoo's bid-only feed
    assert row.spread > 0


def test_import_m1_live_passes_minute_resolution_and_the_configured_max(session):
    client = _StubClient([_price_point("2026-11-13T23:58:00", bid=100.0, ask=100.2)])

    import_m1_live(session, INSTRUMENT, "GOLD", client=client)

    [(epic, resolution, max_points)] = client.calls
    assert epic == "GOLD"
    assert resolution == "MINUTE"
    assert max_points > 0


def test_import_m1_live_is_idempotent(session):
    prices = [_price_point("2026-11-13T23:58:00", bid=100.0, ask=100.2)]

    import_m1_live(session, INSTRUMENT, "GOLD", client=_StubClient(prices))
    import_m1_live(session, INSTRUMENT, "GOLD", client=_StubClient(prices))

    rows = session.scalars(
        select(Candle).where(Candle.instrument == INSTRUMENT, Candle.timeframe == "M1")
    ).all()
    assert len(rows) == 1  # ON CONFLICT DO NOTHING, same convention as yahoo_importer


def test_import_m1_live_returns_zero_on_an_empty_response(session):
    count = import_m1_live(session, INSTRUMENT, "GOLD", client=_StubClient([]))
    assert count == 0


def test_import_m1_live_handles_a_missing_volume(session):
    point = _price_point("2026-11-13T23:58:00", bid=100.0, ask=100.2, volume=None)

    import_m1_live(session, INSTRUMENT, "GOLD", client=_StubClient([point]))

    row = session.scalar(
        select(Candle).where(Candle.instrument == INSTRUMENT, Candle.timeframe == "M1")
    )
    assert row.volume == 0
