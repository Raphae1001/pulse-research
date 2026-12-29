from datetime import UTC, datetime, timedelta

from sqlalchemy.dialects.postgresql import insert

from pulse.collectors.coverage import is_source_silent, news_coverage_state
from pulse.db.models import NewsItem, ServiceHeartbeat
from pulse.timeutil import utcnow


def _add_news_item(session, published_at: datetime, detected_at: datetime | None = None) -> None:
    now = detected_at or utcnow()
    session.execute(
        insert(NewsItem).values(
            source="gdelt",
            title="Gold prices rise on Fed rate cut bets",
            url=f"https://example.com/{published_at.isoformat()}",
            published_at=published_at,
            detected_at=now,
            topics="gold,fed",
            created_at=now,
        )
    )
    session.commit()


def test_news_coverage_state_is_not_collected_before_collection_started(session):
    _add_news_item(
        session, datetime(2024, 1, 10, tzinfo=UTC), detected_at=datetime(2024, 1, 10, tzinfo=UTC)
    )

    state = news_coverage_state(
        session, datetime(2024, 1, 1, tzinfo=UTC), datetime(2024, 1, 2, tzinfo=UTC)
    )

    assert state == "not_collected"


def test_news_coverage_state_is_present_when_a_matching_item_exists(session):
    detected = datetime(2024, 1, 1, tzinfo=UTC)
    _add_news_item(session, datetime(2024, 1, 10, 12, tzinfo=UTC), detected_at=detected)

    state = news_coverage_state(
        session, datetime(2024, 1, 10, tzinfo=UTC), datetime(2024, 1, 11, tzinfo=UTC)
    )

    assert state == "present"


def test_news_coverage_state_is_absent_when_collecting_but_nothing_in_window(session):
    detected = datetime(2024, 1, 1, tzinfo=UTC)
    _add_news_item(session, datetime(2024, 1, 1, tzinfo=UTC), detected_at=detected)

    state = news_coverage_state(
        session, datetime(2024, 1, 20, tzinfo=UTC), datetime(2024, 1, 21, tzinfo=UTC)
    )

    assert state == "absent"


def test_is_source_silent_true_when_never_reported(session):
    assert is_source_silent(session, "collector.news.gdelt") is True


def test_is_source_silent_false_when_recently_reported(session):
    session.execute(
        insert(ServiceHeartbeat).values(service="collector.news.gdelt", last_seen_at=utcnow())
    )
    session.commit()

    assert is_source_silent(session, "collector.news.gdelt") is False


def test_is_source_silent_true_when_stale(session):
    stale = utcnow() - timedelta(hours=7)
    session.execute(
        insert(ServiceHeartbeat).values(service="collector.news.gdelt", last_seen_at=stale)
    )
    session.commit()

    assert is_source_silent(session, "collector.news.gdelt") is True


def test_is_source_silent_respects_a_custom_threshold(session):
    four_hours_ago = utcnow() - timedelta(hours=4)
    session.execute(
        insert(ServiceHeartbeat).values(service="collector.news.gdelt", last_seen_at=four_hours_ago)
    )
    session.commit()

    assert (
        is_source_silent(session, "collector.news.gdelt", max_silence=timedelta(hours=6)) is False
    )
    assert is_source_silent(session, "collector.news.gdelt", max_silence=timedelta(hours=3)) is True
