"""FastAPI application."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Response, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from pulse import __version__
from pulse.api import auth_routes, journal_routes, live_routes, performance_routes, system_routes
from pulse.config import get_settings
from pulse.db.models import ServiceHeartbeat
from pulse.db.session import get_session
from pulse.timeutil import utcnow

# The PWA's own dev server (Vite) runs on a different origin than the
# API during development; the session cookie needs allow_credentials
# plus an explicit origin list (never "*", which browsers refuse to
# combine with credentials anyway).
DEV_FRONTEND_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]


class WorkerStatus(BaseModel):
    last_seen_at: datetime | None
    stale: bool


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    env: str
    trading_mode: str
    time_utc: datetime
    database: Literal["ok", "error"]
    worker: WorkerStatus


app = FastAPI(title="PULSE", version=__version__)
app.add_middleware(
    CORSMiddleware,
    allow_origins=DEV_FRONTEND_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_routes.router)
app.include_router(live_routes.router)
app.include_router(journal_routes.router)
app.include_router(performance_routes.router)
app.include_router(system_routes.router)


@app.get("/health", response_model=Health)
def health(response: Response, session: Annotated[Session, Depends(get_session)]) -> Health:
    settings = get_settings()
    now = utcnow()

    db_ok = True
    last_seen: datetime | None = None
    try:
        session.execute(text("SELECT 1"))
        last_seen = session.scalar(
            select(ServiceHeartbeat.last_seen_at).where(ServiceHeartbeat.service == "worker")
        )
    except Exception:
        db_ok = False

    # Worker is stale if it has not reported within 3 heartbeat intervals.
    stale = last_seen is None or (now - last_seen).total_seconds() > 3 * (
        settings.worker_heartbeat_seconds
    )

    if not db_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return Health(
        status="ok" if db_ok and not stale else "degraded",
        version=__version__,
        env=settings.env,
        trading_mode=settings.trading_mode,
        time_utc=now,
        database="ok" if db_ok else "error",
        worker=WorkerStatus(last_seen_at=last_seen, stale=stale),
    )
