"""FastAPI dependency gating every protected PWA endpoint behind a
valid session cookie (`pulse.auth.security`).
"""

from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy.orm import Session

from pulse.auth.security import SESSION_COOKIE_NAME, read_session_token
from pulse.config import get_settings
from pulse.db.models import User
from pulse.db.session import get_session


def get_current_user(
    session: Annotated[Session, Depends(get_session)],
    pulse_session: Annotated[str | None, Cookie(alias=SESSION_COOKIE_NAME)] = None,
) -> User:
    settings = get_settings()
    if not settings.session_secret_key:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "PULSE_SESSION_SECRET_KEY is not configured"
        )
    if pulse_session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not authenticated")

    payload = read_session_token(pulse_session, secret_key=settings.session_secret_key)
    if payload is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "session expired or invalid")

    user = session.get(User, payload.user_id)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "user no longer exists")
    return user
