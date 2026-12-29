"""The news coverage 3-state field (known present, known absent, not
collected) and the silence alert for a collector gone quiet too long.

Known simplification: `news_coverage_state` only distinguishes "before
collection ever started" (not_collected) from "after" (present/absent).
It does not reconstruct a mid-stream outage inside the collected era as
its own not_collected gap -- that would need a full run history, not
just NewsItem rows and the latest heartbeat. Revisit if an outage inside
the collected period ever needs to be told apart from genuine silence.
"""

from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pulse.db.models import NewsItem, ServiceHeartbeat
from pulse.timeutil import utcnow

CoverageState = Literal["present", "absent", "not_collected"]

DEFAULT_MAX_SILENCE = timedelta(hours=6)


def news_coverage_state(
    session: Session, window_start: datetime, window_end: datetime, *, source: str | None = None
) -> CoverageState:
    collection_started_query = select(func.min(NewsItem.detected_at))
    if source is not None:
        collection_started_query = collection_started_query.where(NewsItem.source == source)
    collection_started_at = session.scalar(collection_started_query)

    if collection_started_at is None or window_end < collection_started_at:
        return "not_collected"

    has_item_query = select(NewsItem.id).where(
        NewsItem.published_at >= window_start, NewsItem.published_at <= window_end
    )
    if source is not None:
        has_item_query = has_item_query.where(NewsItem.source == source)
    has_item = session.scalar(has_item_query.limit(1))

    return "present" if has_item is not None else "absent"


def is_source_silent(
    session: Session, service: str, *, max_silence: timedelta = DEFAULT_MAX_SILENCE
) -> bool:
    """True if `service` has never reported a heartbeat, or hasn't in
    over `max_silence` -- the "silent for more than 6h" alert condition.
    """
    last_seen = session.scalar(
        select(ServiceHeartbeat.last_seen_at).where(ServiceHeartbeat.service == service)
    )
    if last_seen is None:
        return True
    return (utcnow() - last_seen) > max_silence
