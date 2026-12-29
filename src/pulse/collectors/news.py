"""News collectors: GDELT (free, no key) and RSS feeds. Title, link,
source and timestamps only -- never the article body. A background
collector: it has no influence on signals until a positive
out-of-sample ablation says otherwise.

RSS feed URLs aren't configured (`RSS_FEEDS` is empty):
`fetch_rss_articles` is built and tested, just not pointed at anything
until a list of outlets is chosen.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

import feedparser
import httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from pulse.collectors.topics import matched_topics
from pulse.db.models import NewsItem
from pulse.timeutil import utcnow

log = logging.getLogger("pulse.collectors.news")

USER_AGENT = "pulse-news-collector/0.1 (personal research tool; no credentials sent)"
GDELT_API_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_SOURCE = "gdelt"

# (source_name, feed_url) pairs. Empty by default -- see module docstring.
RSS_FEEDS: list[tuple[str, str]] = []


@dataclass(frozen=True)
class RawNewsItem:
    source: str
    title: str
    url: str
    published_at: datetime


def fetch_gdelt_articles(
    client: httpx.Client,
    *,
    query: str = 'gold OR "federal reserve" OR inflation OR "interest rate"',
    max_records: int = 50,
) -> list[RawNewsItem]:
    response = client.get(
        GDELT_API_URL,
        params={
            "query": query,
            "mode": "artlist",
            "format": "json",
            "maxrecords": max_records,
            "sort": "datedesc",
        },
    )
    response.raise_for_status()
    data = response.json()

    items = []
    for article in data.get("articles", []):
        seendate = article.get("seendate")
        title = article.get("title")
        url = article.get("url")
        if not (seendate and title and url):
            continue
        published_at = datetime.strptime(seendate, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
        items.append(
            RawNewsItem(source=GDELT_SOURCE, title=title, url=url, published_at=published_at)
        )
    return items


def fetch_rss_articles(client: httpx.Client, source_name: str, feed_url: str) -> list[RawNewsItem]:
    response = client.get(feed_url)
    response.raise_for_status()
    parsed = feedparser.parse(response.content)

    items = []
    for entry in parsed.entries:
        title = entry.get("title")
        url = entry.get("link")
        published = entry.get("published_parsed") or entry.get("updated_parsed")
        if not (title and url and published):
            continue
        published_at = datetime(*published[:6], tzinfo=UTC)
        items.append(
            RawNewsItem(source=source_name, title=title, url=url, published_at=published_at)
        )
    return items


def filter_relevant(items: list[RawNewsItem]) -> list[tuple[RawNewsItem, list[str]]]:
    matched = [(item, matched_topics(item.title)) for item in items]
    return [(item, topics) for item, topics in matched if topics]


def record_news_items(session: Session, matched: list[tuple[RawNewsItem, list[str]]]) -> int:
    """Insert new items, deduplicated by URL. Returns how many rows the
    statement touched (a URL seen before contributes 0, not an error).
    """
    if not matched:
        return 0
    now = utcnow()
    rows = [
        {
            "source": item.source,
            "title": item.title,
            "url": item.url,
            "published_at": item.published_at,
            "detected_at": now,
            "topics": ",".join(topics),
            "created_at": now,
        }
        for item, topics in matched
    ]
    stmt = insert(NewsItem).values(rows)
    stmt = stmt.on_conflict_do_nothing(index_elements=[NewsItem.url]).returning(NewsItem.id)
    inserted = session.execute(stmt).fetchall()
    session.commit()
    return len(inserted)


def collect_all(client: httpx.Client, session: Session) -> int:
    """Fetch GDELT + every configured RSS feed, filter, and record.
    Returns the number of genuinely new items. A single feed failing
    (network error, bad response) is logged and skipped rather than
    aborting the whole run -- one flaky source shouldn't block the rest.
    """
    raw: list[RawNewsItem] = []
    try:
        raw.extend(fetch_gdelt_articles(client))
    except httpx.HTTPError as exc:
        log.warning("GDELT fetch failed: %s", exc)

    for source_name, feed_url in RSS_FEEDS:
        try:
            raw.extend(fetch_rss_articles(client, source_name, feed_url))
        except httpx.HTTPError as exc:
            log.warning("RSS fetch failed for %s: %s", source_name, exc)

    return record_news_items(session, filter_relevant(raw))
