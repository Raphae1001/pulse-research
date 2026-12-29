from sqlalchemy import select

from pulse.db.models import ServiceHeartbeat
from pulse.worker.heartbeat import beat


def test_beat_upserts_single_row(session):
    beat(session)
    first = session.scalar(select(ServiceHeartbeat.last_seen_at))
    beat(session)
    rows = session.scalars(select(ServiceHeartbeat)).all()
    assert len(rows) == 1
    assert rows[0].last_seen_at >= first
    assert rows[0].last_seen_at.utcoffset().total_seconds() == 0
