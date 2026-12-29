from decimal import Decimal

import httpx
from sqlalchemy import select

from pulse.collectors.polymarket import (
    RawMarketSnapshot,
    fetch_markets,
    filter_relevant,
    record_snapshot,
)
from pulse.db.models import PolymarketSnapshot

GAMMA_RESPONSE = [
    {
        "conditionId": "0xfed123",
        "question": "Will the Fed cut rates in March?",
        "outcomes": '["Yes", "No"]',
        "outcomePrices": '["0.63", "0.37"]',
        "volume": "12345.67",
    },
    {
        "conditionId": "0xunrelated",
        "question": "Will the local team win the championship?",
        "outcomes": '["Yes", "No"]',
        "outcomePrices": '["0.10", "0.90"]',
        "volume": "500",
    },
    {
        # missing outcomePrices -- must be skipped, not crash
        "conditionId": "0xbroken",
        "question": "Gold above $3000 by year end?",
        "outcomes": '["Yes", "No"]',
    },
]


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_markets_parses_string_encoded_lists_and_skips_incomplete_rows():
    def handler(request):
        return httpx.Response(200, json=GAMMA_RESPONSE)

    with _client(handler) as client:
        markets = fetch_markets(client)

    assert len(markets) == 2  # the one missing outcomePrices is dropped
    fed_market = next(m for m in markets if m.market_id == "0xfed123")
    assert fed_market.outcome_prices == {"Yes": 0.63, "No": 0.37}
    assert fed_market.volume == Decimal("12345.67")


def test_fetch_markets_merges_the_untagged_listing_with_every_relevant_tag():
    from pulse.collectors.polymarket import RELEVANT_TAG_IDS

    seen_tag_ids = []

    def handler(request):
        tag_id = request.url.params.get("tag_id")
        seen_tag_ids.append(int(tag_id) if tag_id else None)
        if tag_id == str(RELEVANT_TAG_IDS[0]):
            # A tag-only market the untagged call never returns.
            return httpx.Response(
                200,
                json=[
                    {
                        "conditionId": "0xtagonly",
                        "question": "Will inflation exceed 5% in 2026?",
                        "outcomes": '["Yes", "No"]',
                        "outcomePrices": '["0.2", "0.8"]',
                    }
                ],
            )
        return httpx.Response(200, json=GAMMA_RESPONSE)

    with _client(handler) as client:
        markets = fetch_markets(client)

    # One untagged call plus one call per relevant tag id.
    assert seen_tag_ids.count(None) == 1
    assert sorted(t for t in seen_tag_ids if t is not None) == sorted(RELEVANT_TAG_IDS)
    market_ids = {m.market_id for m in markets}
    assert "0xtagonly" in market_ids  # found only via the tag-scoped call
    assert "0xfed123" in market_ids  # still found via the untagged call
    assert len(markets) == 3  # deduped: 0xfed123/0xunrelated repeated across calls, 0xtagonly new


def test_filter_relevant_keeps_only_matching_topics():
    markets = [
        RawMarketSnapshot("a", "Will the Fed cut rates in March?", {"Yes": 0.63}, None),
        RawMarketSnapshot("b", "Will the local team win the championship?", {"Yes": 0.1}, None),
    ]

    result = filter_relevant(markets)

    assert len(result) == 1
    assert result[0][0].market_id == "a"
    assert "fed" in result[0][1]


def test_record_snapshot_is_idempotent_within_the_same_hour(session):
    market = RawMarketSnapshot("a", "Will the Fed cut rates?", {"Yes": 0.6, "No": 0.4}, None)
    matched = [(market, ["fed"])]

    first = record_snapshot(session, matched)
    second = record_snapshot(session, matched)

    assert first == 1
    assert second == 0
    rows = session.scalars(select(PolymarketSnapshot)).all()
    assert len(rows) == 1
    assert rows[0].topics == "fed"


def test_record_snapshot_with_nothing_to_record_is_a_noop(session):
    assert record_snapshot(session, []) == 0


def test_record_snapshot_accepts_a_real_length_condition_id(session):
    # Polymarket's real conditionId: "0x" + 64 hex chars = 66.
    market_id = "0x" + "a" * 64
    assert len(market_id) == 66
    market = RawMarketSnapshot(market_id, "Will inflation exceed 5%?", {"Yes": 0.2}, None)

    count = record_snapshot(session, [(market, ["inflation"])])

    assert count == 1
    row = session.scalar(select(PolymarketSnapshot))
    assert row.market_id == market_id
