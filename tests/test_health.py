from datetime import timedelta

from pulse.db.models import ServiceHeartbeat
from pulse.timeutil import utcnow
from pulse.worker.heartbeat import beat


def test_health_db_ok_worker_missing(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["database"] == "ok"
    assert body["worker"]["stale"] is True
    assert body["status"] == "degraded"


def test_health_ok_after_worker_heartbeat(client, session):
    beat(session)
    r = client.get("/health")
    body = r.json()
    assert r.status_code == 200
    assert body["status"] == "ok"
    assert body["worker"]["stale"] is False


def test_health_stale_worker(client, session):
    session.add(ServiceHeartbeat(service="worker", last_seen_at=utcnow() - timedelta(hours=1)))
    session.flush()
    assert client.get("/health").json()["worker"]["stale"] is True


def test_health_reports_utc_time(client):
    t = client.get("/health").json()["time_utc"]
    assert t.endswith("Z") or t.endswith("+00:00")
