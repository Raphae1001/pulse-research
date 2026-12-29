"""System page: health of every background job (feeds, collectors,
daily backup), the database itself, and which shadow model version is
currently loaded per instrument. Auto-restart is already handled by
Docker's own `restart: unless-stopped`; this page is the visibility
half of that.
"""

from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pulse.auth.dependencies import get_current_user
from pulse.config import get_settings
from pulse.db.models import ServiceHeartbeat
from pulse.db.session import get_session
from pulse.live.config import LIVE_INSTRUMENTS
from pulse.ml.shadow import load_shadow_model
from pulse.timeutil import utcnow

router = APIRouter(prefix="/system", tags=["system"], dependencies=[Depends(get_current_user)])

# Mirrors pulse.worker.main's own service names -- duplicated here
# (not imported) because importing worker/main.py would also import
# APScheduler's job-registration side effects into the API process.
WORKER_SERVICE = "worker"
NEWS_SERVICE = "collector.news"
POLYMARKET_SERVICE = "collector.polymarket"
LIVE_SERVICE_BY_INSTRUMENT = {
    c.instrument: f"live.{c.instrument.lower()}" for c in LIVE_INSTRUMENTS
}
BACKUP_SERVICE = "backup.daily"

COLLECTOR_MAX_SILENCE = timedelta(hours=6)
BACKUP_MAX_SILENCE = timedelta(hours=25)  # daily cron + a little slop


class ServiceHealthOut(BaseModel):
    service: str
    label: str
    last_seen_at: str | None
    age_seconds: float | None
    stale: bool


class BackupHealthOut(BaseModel):
    configured: bool
    last_seen_at: str | None
    age_seconds: float | None
    stale: bool


class ShadowModelOut(BaseModel):
    instrument: str
    loaded: bool
    model_family: str | None
    k: int | None
    trained_through: str | None


class SystemStatusOut(BaseModel):
    database: str
    worker: ServiceHealthOut
    feeds: list[ServiceHealthOut]
    collectors: list[ServiceHealthOut]
    backup: BackupHealthOut
    shadow_models: list[ShadowModelOut]


def _heartbeat(session: Session, service: str) -> datetime | None:
    return session.scalar(
        select(ServiceHeartbeat.last_seen_at).where(ServiceHeartbeat.service == service)
    )


def _service_health(
    session: Session, *, service: str, label: str, max_silence: timedelta
) -> ServiceHealthOut:
    last_seen = _heartbeat(session, service)
    now = utcnow()
    age_seconds = (now - last_seen).total_seconds() if last_seen else None
    stale = last_seen is None or (now - last_seen) > max_silence
    return ServiceHealthOut(
        service=service,
        label=label,
        last_seen_at=last_seen.isoformat() if last_seen else None,
        age_seconds=age_seconds,
        stale=stale,
    )


def _backup_health(session: Session) -> BackupHealthOut:
    settings = get_settings()
    configured = bool(settings.backup_dir and settings.backup_passphrase)
    last_seen = _heartbeat(session, BACKUP_SERVICE)
    now = utcnow()
    age_seconds = (now - last_seen).total_seconds() if last_seen else None
    stale = configured and (last_seen is None or (now - last_seen) > BACKUP_MAX_SILENCE)
    return BackupHealthOut(
        configured=configured,
        last_seen_at=last_seen.isoformat() if last_seen else None,
        age_seconds=age_seconds,
        stale=stale,
    )


def _shadow_model_status(instrument: str) -> ShadowModelOut:
    shadow = load_shadow_model(instrument)
    if shadow is None:
        return ShadowModelOut(
            instrument=instrument, loaded=False, model_family=None, k=None, trained_through=None
        )
    return ShadowModelOut(
        instrument=instrument,
        loaded=True,
        model_family=type(shadow.model).__name__,
        k=shadow.k,
        trained_through=shadow.trained_through,
    )


@router.get("/status", response_model=SystemStatusOut)
def system_status(session: Annotated[Session, Depends(get_session)]) -> SystemStatusOut:
    try:
        session.execute(text("SELECT 1"))
        database = "ok"
    except SQLAlchemyError:
        database = "error"

    settings = get_settings()
    worker = _service_health(
        session,
        service=WORKER_SERVICE,
        label="Worker (boucle generale)",
        max_silence=timedelta(seconds=3 * settings.worker_heartbeat_seconds),
    )
    feeds = [
        _service_health(
            session,
            service=service,
            label=f"Flux live {instrument}",
            max_silence=COLLECTOR_MAX_SILENCE,
        )
        for instrument, service in LIVE_SERVICE_BY_INSTRUMENT.items()
    ]
    collectors = [
        _service_health(
            session,
            service=NEWS_SERVICE,
            label="Collecteur news",
            max_silence=COLLECTOR_MAX_SILENCE,
        ),
        _service_health(
            session,
            service=POLYMARKET_SERVICE,
            label="Collecteur Polymarket",
            max_silence=COLLECTOR_MAX_SILENCE,
        ),
    ]
    shadow_models = [_shadow_model_status(c.instrument) for c in LIVE_INSTRUMENTS]

    return SystemStatusOut(
        database=database,
        worker=worker,
        feeds=feeds,
        collectors=collectors,
        backup=_backup_health(session),
        shadow_models=shadow_models,
    )
