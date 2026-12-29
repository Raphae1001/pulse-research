"""Login/logout for the PWA's single pre-provisioned user (password +
TOTP). No registration endpoint -- see `pulse.db.models.User`'s
docstring.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from pulse.audit import LOGIN_FAILED, LOGIN_LOCKED_OUT, LOGIN_SUCCESS, log_event
from pulse.auth.dependencies import get_current_user
from pulse.auth.security import (
    SESSION_COOKIE_NAME,
    SESSION_MAX_AGE_SECONDS,
    clear_failed_attempts,
    create_session_token,
    is_locked_out,
    record_failed_attempt,
    verify_password,
    verify_totp,
)
from pulse.config import get_settings
from pulse.db.models import User
from pulse.db.session import get_session

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str
    password: str
    totp_code: str


class UserInfo(BaseModel):
    username: str


@router.post("/login", response_model=UserInfo)
def login(
    body: LoginRequest,
    response: Response,
    session: Annotated[Session, Depends(get_session)],
) -> UserInfo:
    settings = get_settings()
    if not settings.session_secret_key:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "auth is not configured")

    if is_locked_out(body.username):
        log_event(session, LOGIN_LOCKED_OUT, {"username": body.username})
        session.commit()
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "too many failed attempts -- try again later"
        )

    user = session.scalar(select(User).where(User.username == body.username))
    valid = (
        user is not None
        and verify_password(body.password, user.password_hash)
        and verify_totp(user.totp_secret, body.totp_code)
    )
    if not valid:
        record_failed_attempt(body.username)
        log_event(session, LOGIN_FAILED, {"username": body.username})
        session.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid credentials")

    clear_failed_attempts(body.username)
    log_event(session, LOGIN_SUCCESS, {"username": user.username})
    token = create_session_token(
        user_id=user.id, username=user.username, secret_key=settings.session_secret_key
    )
    response.set_cookie(
        SESSION_COOKIE_NAME,
        token,
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=settings.env == "prod",
    )
    session.commit()
    return UserInfo(username=user.username)


@router.post("/logout")
def logout(response: Response) -> dict[str, bool]:
    # Always succeeds, even with an already-expired/invalid cookie --
    # the point is clearing the client's cookie, not proving who asked.
    # Not worth auditing on its own; LOGIN_SUCCESS/FAILED/LOCKED_OUT
    # are the security-relevant auth events.
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"ok": True}


@router.get("/me", response_model=UserInfo)
def me(user: Annotated[User, Depends(get_current_user)]) -> UserInfo:
    return UserInfo(username=user.username)
