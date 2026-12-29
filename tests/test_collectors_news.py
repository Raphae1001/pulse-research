from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import select

from pulse.collectors.news import (
    RawNewsItem,
    fetch_gdelt_articles,
    fetch_rss_articles,
    filter_relevant,
    record_news_items,
)
from pulse.db.models import NewsItem

GDELT_RESPONSE = {
    "articles": [
        {
            "seendate": "20240102123000",
            "title": "Gold prices rise on Fed rate cut bets",
            "url": "https://example.com/gold-rally",
        },
        {
            "seendate": "20240102123100",
            "title": "Local bakery wins regional pastry award",
            "url": "https://example.com/bakery",
        },
        {
            # missing url -- must be skipped, not crash
            "seendate": "20240102123200",
            "title": "Missing url article",
        },
    ]
}

RSS_XML = b"""<?xml version="1.0"?>
<rss version="2.0"><channel>
<item>
<title>US inflation data surprises markets</title>
<link>https://example.com/inflation</link>
<pubDate>Tue, 02 Jan 2024 12:00:00 GMT</pubDate>
</item>
</channel></rss>
"""


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_gdelt_articles_parses_and_skips_incomplete_rows():
    def handler(request):
        return httpx.Response(200, json=GDELT_RESPONSE)

    with _client(handler) as client:
        items = fetch_gdelt_articles(client)

    assert len(items) == 2  # the one missing a url is dropped
    assert items[0].title == "Gold prices rise on Fed rate cut bets"
    assert items[0].source == "gdelt"
    assert items[0].published_at.isoformat() == "2024-01-02T12:30:00+00:00"


def test_fetch_rss_articles_parses_entries():
    def handler(request):
        return httpx.Response(200, content=RSS_XML)

    with _client(handler) as client:
        items = fetch_rss_articles(client, "example-feed", "https://example.com/rss")

    assert len(items) == 1
    assert items[0].source == "example-feed"
    assert items[0].url == "https://example.com/inflation"
    assert items[0].title == "US inflation data surprises markets"


def test_filter_relevant_keeps_only_matching_topics():
    items = [
        RawNewsItem(
            source="gdelt",
            title="Gold prices rise on Fed rate cut bets",
            url="https://example.com/a",
            published_at=None,
        ),
        RawNewsItem(
            source="gdelt",
            title="Local bakery wins regional pastry award",
            url="https://example.com/b",
            published_at=None,
        ),
    ]

    result = filter_relevant(items)

    assert len(result) == 1
    assert result[0][0].url == "https://example.com/a"
    assert "gold" in result[0][1]


@pytest.fixture
def gold_item():
    return RawNewsItem(
        source="gdelt",
        title="Gold prices rise on Fed rate cut bets",
        url="https://example.com/gold-rally",
        published_at=datetime(2024, 1, 2, 12, 30, tzinfo=UTC),
    )


def test_record_news_items_is_idempotent_on_url(session, gold_item):
    matched = [(gold_item, ["gold", "fed"])]

    first = record_news_items(session, matched)
    second = record_news_items(session, matched)

    assert first == 1
    assert second == 0  # same URL again: no new row
    rows = session.scalars(select(NewsItem)).all()
    assert len(rows) == 1
    assert rows[0].topics == "gold,fed"


def test_record_news_items_with_nothing_to_record_is_a_noop(session):
    assert record_news_items(session, []) == 0
