"""Polymarket snapshot collector (Gamma API, free, no key). Hourly
snapshots of markets relevant to gold/Fed/dollar/inflation/geopolitics.
Same role as `news.py`: background collection only, no influence on
signals.
"""

import json
import logging
from dataclasses import dataclass
from decimal import Decimal

import httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from pulse.collectors.topics import matched_topics
from pulse.db.models import PolymarketSnapshot
from pulse.timeutil import utcnow

log = logging.getLogger("pulse.collectors.polymarket")

USER_AGENT = "pulse-polymarket-collector/0.1 (personal research tool; no credentials sent)"
GAMMA_API_URL = "https://gamma-api.polymarket.com/markets"

# Gamma's default (untagged) /markets listing is sorted by trending
# activity, which is dominated by sports and entertainment questions --
# verified empirically (2026-11-09) that the top 100 active markets
# included zero gold/Fed/inflation-relevant ones. These tag ids (looked
# up via GET /tags on the same date) scope the fetch to categories that
# actually contain them: "Macro Indicators", "Macro Graph",
# "Macro Single", "Commodities", "interest rates", "recession",
# "Economic Policy". `matched_topics` still filters the result, so an
# off-topic market inside one of these tags is dropped same as before.
RELEVANT_TAG_IDS: tuple[int, ...] = (102000, 101247, 101250, 101031, 131, 100201, 101800)


@dataclass(frozen=True)
class RawMarketSnapshot:
    market_id: str
    question: str
    outcome_prices: dict[str, float]
    volume: Decimal | None


def _parse_market(market: dict) -> RawMarketSnapshot | None:
    market_id = market.get("conditionId") or market.get("id")
    question = market.get("question")
    outcomes = market.get("outcomes")
    prices = market.get("outcomePrices")
    if not (market_id and question and outcomes and prices):
        return None
    # Gamma often serializes these list fields as JSON strings.
    if isinstance(outcomes, str):
        outcomes = json.loads(outcomes)
    if isinstance(prices, str):
        prices = json.loads(prices)
    outcome_prices = dict(zip(outcomes, (float(p) for p in prices), strict=False))
    volume_raw = market.get("volume")
    return RawMarketSnapshot(
        market_id=str(market_id),
        question=question,
        outcome_prices=outcome_prices,
        volume=Decimal(str(volume_raw)) if volume_raw is not None else None,
    )


def fetch_markets(client: httpx.Client, *, limit: int = 200) -> list[RawMarketSnapshot]:
    """Fetches the untagged (trending-sorted) listing plus every
    `RELEVANT_TAG_IDS` category, deduplicated by market id -- see
    `RELEVANT_TAG_IDS`'s comment for why the untagged listing alone
    misses almost everything relevant.
    """
    by_id: dict[str, RawMarketSnapshot] = {}

    def _fetch(params: dict) -> None:
        response = client.get(GAMMA_API_URL, params=params)
        response.raise_for_status()
        for market in response.json():
            parsed = _parse_market(market)
            if parsed is not None:
                by_id[parsed.market_id] = parsed

    _fetch({"limit": limit, "active": "true", "closed": "false"})
    for tag_id in RELEVANT_TAG_IDS:
        _fetch({"limit": limit, "active": "true", "closed": "false", "tag_id": tag_id})

    return list(by_id.values())


def filter_relevant(markets: list[RawMarketSnapshot]) -> list[tuple[RawMarketSnapshot, list[str]]]:
    matched = [(m, matched_topics(m.question)) for m in markets]
    return [(m, topics) for m, topics in matched if topics]


def record_snapshot(session: Session, matched: list[tuple[RawMarketSnapshot, list[str]]]) -> int:
    """Insert one snapshot per market, deduplicated on (market_id,
    snapshot_at) -- running the job twice within the same hour (same
    `snapshot_at`) is a no-op for rows already recorded.
    """
    if not matched:
        return 0
    now = utcnow()
    snapshot_at = now.replace(minute=0, second=0, microsecond=0)
    rows = [
        {
            "market_id": market.market_id,
            "question": market.question,
            "topics": ",".join(topics),
            "outcome_prices": market.outcome_prices,
            "volume": market.volume,
            "snapshot_at": snapshot_at,
            "created_at": now,
        }
        for market, topics in matched
    ]
    stmt = insert(PolymarketSnapshot).values(rows)
    stmt = stmt.on_conflict_do_nothing(
        index_elements=[PolymarketSnapshot.market_id, PolymarketSnapshot.snapshot_at]
    ).returning(PolymarketSnapshot.id)
    inserted = session.execute(stmt).fetchall()
    session.commit()
    return len(inserted)


def collect_all(client: httpx.Client, session: Session) -> int:
    try:
        markets = fetch_markets(client)
    except httpx.HTTPError as exc:
        log.warning("Polymarket fetch failed: %s", exc)
        return 0
    return record_snapshot(session, filter_relevant(markets))
