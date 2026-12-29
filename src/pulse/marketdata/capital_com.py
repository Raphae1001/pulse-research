"""Capital.com REST API client -- READ-ONLY market data (demo account).
PULSE never automates an order: Capital.com's API is only ever used to
open a session and read epics/quotes/price history, never to place,
modify, or cancel anything. `tests/test_capital_com_read_only.py` fails
the moment any code anywhere calls a `/positions` or `/workingorders`
endpoint.

Session model (Capital.com's own docs): `POST /api/v1/session` with the
API key in the `X-CAP-API-KEY` header and `{identifier, password}` in
the body returns two tokens in the RESPONSE HEADERS, `CST` and
`X-SECURITY-TOKEN` -- both must be sent on every subsequent request.
The session expires after ~10 minutes of inactivity; `_auth_headers`
transparently reopens it.

Epic codes (Capital.com's instrument identifiers) are deliberately not
hardcoded here -- `search_epic` looks them up live, since discovering
the exact epics for gold/US100/WTI is itself part of the first
connectivity test.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx

from pulse.timeutil import utcnow

log = logging.getLogger("pulse.marketdata.capital_com")

DEMO_BASE_URL = "https://demo-api-capital.backend-capital.com"
SESSION_TTL = timedelta(minutes=10)
SESSION_PATH = "/api/v1/session"
MARKETS_PATH = "/api/v1/markets"
PRICES_PATH = "/api/v1/prices/{epic}"


@dataclass(frozen=True)
class CapitalComSession:
    cst: str
    security_token: str
    opened_at: datetime


class CapitalComAuthError(RuntimeError):
    """Session open failed (bad key/identifier/password, or no API
    access) -- deliberately NOT a subclass of httpx's error, so a
    caller can't accidentally retry it the way a transient network
    error should be retried."""


class CapitalComClient:
    """One client = one broker session, auto-renewed on expiry. Never
    call `_client` or any `/positions`/`/workingorders` path directly
    from outside this module -- see the module docstring.
    """

    def __init__(
        self,
        *,
        api_key: str,
        identifier: str,
        password: str,
        base_url: str = DEMO_BASE_URL,
        client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self._identifier = identifier
        self._password = password
        self._owns_client = client is None
        self._client = client or httpx.Client(base_url=base_url, timeout=15.0)
        self._session: CapitalComSession | None = None

    def _session_expired(self, now) -> bool:
        return self._session is None or now - self._session.opened_at >= SESSION_TTL

    def _open_session(self) -> CapitalComSession:
        response = self._client.post(
            SESSION_PATH,
            headers={"X-CAP-API-KEY": self._api_key},
            json={"identifier": self._identifier, "password": self._password},
        )
        if response.status_code >= 400:
            raise CapitalComAuthError(
                f"Capital.com session open failed: HTTP {response.status_code}"
            )
        try:
            cst = response.headers["CST"]
            security_token = response.headers["X-SECURITY-TOKEN"]
        except KeyError as exc:
            raise CapitalComAuthError(
                "Capital.com session response missing CST/X-SECURITY-TOKEN headers"
            ) from exc
        self._session = CapitalComSession(
            cst=cst, security_token=security_token, opened_at=utcnow()
        )
        log.info("capital.com session opened")
        return self._session

    def _auth_headers(self) -> dict[str, str]:
        now = utcnow()
        if self._session_expired(now):
            log.info("capital.com session missing or expired -- reconnecting")
            self._open_session()
        session = self._session
        assert session is not None  # _open_session always sets it or raises
        return {"CST": session.cst, "X-SECURITY-TOKEN": session.security_token}

    def search_epic(self, search_term: str) -> list[dict]:
        """Read-only market search, e.g. `search_epic("Gold")`."""
        response = self._client.get(
            MARKETS_PATH, headers=self._auth_headers(), params={"searchTerm": search_term}
        )
        response.raise_for_status()
        return response.json().get("markets", [])

    def get_quote(self, epic: str) -> dict:
        """Read-only current bid/offer snapshot for one epic."""
        response = self._client.get(f"{MARKETS_PATH}/{epic}", headers=self._auth_headers())
        response.raise_for_status()
        return response.json()

    def get_recent_prices(
        self, epic: str, *, resolution: str = "MINUTE", max_points: int = 10
    ) -> list[dict]:
        """Read-only recent OHLC price history for one epic."""
        response = self._client.get(
            PRICES_PATH.format(epic=epic),
            headers=self._auth_headers(),
            params={"resolution": resolution, "max": max_points},
        )
        response.raise_for_status()
        return response.json().get("prices", [])

    def close(self) -> None:
        if self._session is not None:
            try:
                self._client.delete(SESSION_PATH, headers=self._auth_headers())
            except httpx.HTTPError:
                log.warning("capital.com session close failed (ignored)")
            self._session = None
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "CapitalComClient":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()
