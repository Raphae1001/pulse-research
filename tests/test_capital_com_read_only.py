"""Capital.com (pulse.marketdata.capital_com) is a READ-ONLY market-data
source -- epics and quotes only, never an order or a position. Completes
tests/test_no_broker_automation.py for the one broker PULSE connects to:
fails the instant any code anywhere calls a `/positions` or
`/workingorders` endpoint, rather than relying on code review alone.
"""

import ast
import json
import re
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

import pulse.marketdata.capital_com as capital_com_module
from pulse.marketdata.capital_com import CapitalComClient

SRC = Path(__file__).resolve().parent.parent / "src" / "pulse"

FORBIDDEN_PATH_PATTERN = re.compile(r"/(positions|workingorders)\b", re.IGNORECASE)
BASE_URL = "https://demo-api-capital.backend-capital.com"


def _mocked_client(handler) -> httpx.Client:
    return httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(handler))


def _without_docstrings(source: str) -> str:
    """Blanks every module/class/function docstring line before the
    scan below, so prose EXPLAINING the forbidden paths (as this very
    file's module docstring, and capital_com.py's, both do) can't trip
    the grep -- only an actual string literal used as a real path should
    count.
    """
    tree = ast.parse(source)
    docstring_lines: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if not node.body:
            continue
        first = node.body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            docstring_lines.update(range(first.lineno, first.end_lineno + 1))
    lines = source.splitlines()
    return "\n".join("" if (i + 1) in docstring_lines else line for i, line in enumerate(lines))


def test_no_call_anywhere_targets_a_positions_or_workingorders_endpoint():
    offenders: dict[str, list[str]] = {}
    for path in SRC.rglob("*.py"):
        code_only = _without_docstrings(path.read_text())
        hits = sorted(set(FORBIDDEN_PATH_PATTERN.findall(code_only)))
        if hits:
            offenders[str(path.relative_to(SRC.parent.parent))] = hits
    assert offenders == {}, f"found a /positions or /workingorders reference in: {offenders}"


def test_capital_com_client_has_no_method_named_after_positions_or_orders():
    """Structural backstop behind the string-grep test above: even a
    differently-worded path couldn't do anything real without a method
    on the client to call it through."""
    forbidden_substrings = ("position", "order")
    for name in dir(CapitalComClient):
        if name.startswith("_"):
            continue
        lowered = name.lower()
        assert not any(f in lowered for f in forbidden_substrings), name


def _mock_session_response(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/v1/session" and request.method == "POST":
        return httpx.Response(200, headers={"CST": "cst-token", "X-SECURITY-TOKEN": "sec-token"})
    raise AssertionError(f"unexpected request: {request.method} {request.url}")


def test_open_session_sends_api_key_header_and_credentials_body():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["headers"] = request.headers
        captured["body"] = request.read()
        return httpx.Response(
            200, headers={"CST": "cst-token", "X-SECURITY-TOKEN": "sec-token"}
        )

    client = CapitalComClient(
        api_key="k", identifier="user@example.com", password="pw",
        client=_mocked_client(handler),
    )
    client._open_session()

    assert captured["headers"]["X-CAP-API-KEY"] == "k"
    body = json.loads(captured["body"])
    assert body == {"identifier": "user@example.com", "password": "pw"}


def test_get_quote_reuses_an_unexpired_session_without_reopening_it():
    session_opens = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal session_opens
        if request.url.path == "/api/v1/session":
            session_opens += 1
            return httpx.Response(
                200, headers={"CST": "cst-token", "X-SECURITY-TOKEN": "sec-token"}
            )
        if request.url.path == "/api/v1/markets/GOLD":
            assert request.headers["CST"] == "cst-token"
            assert request.headers["X-SECURITY-TOKEN"] == "sec-token"
            return httpx.Response(200, json={"epic": "GOLD", "bid": 1.0, "offer": 1.1})
        raise AssertionError(f"unexpected request: {request.url}")

    client = CapitalComClient(
        api_key="k", identifier="u", password="p",
        client=_mocked_client(handler),
    )
    client.get_quote("GOLD")
    client.get_quote("GOLD")

    assert session_opens == 1  # second call reused the session, no reconnect


def test_session_auto_reconnects_once_past_the_ttl(monkeypatch):
    session_opens = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal session_opens
        if request.url.path == "/api/v1/session":
            session_opens += 1
            return httpx.Response(
                200, headers={"CST": f"cst-{session_opens}", "X-SECURITY-TOKEN": "sec"}
            )
        if request.url.path == "/api/v1/markets/GOLD":
            return httpx.Response(200, json={"epic": "GOLD"})
        raise AssertionError(f"unexpected request: {request.url}")

    client = CapitalComClient(
        api_key="k", identifier="u", password="p",
        client=_mocked_client(handler),
    )
    client.get_quote("GOLD")
    assert session_opens == 1

    real_utcnow = capital_com_module.utcnow
    monkeypatch.setattr(
        capital_com_module, "utcnow", lambda: real_utcnow() + timedelta(minutes=11)
    )
    client.get_quote("GOLD")
    assert session_opens == 2  # past the 10-minute TTL -- reconnected automatically


def test_open_session_raises_a_capital_com_auth_error_on_bad_credentials():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"errorCode": "error.invalid.details"})

    client = CapitalComClient(
        api_key="k", identifier="u", password="wrong",
        client=_mocked_client(handler),
    )
    with pytest.raises(Exception) as exc_info:
        client.get_quote("GOLD")
    assert "Capital.com session open failed" in str(exc_info.value)


def test_search_epic_returns_the_markets_list():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/session":
            return httpx.Response(200, headers={"CST": "c", "X-SECURITY-TOKEN": "s"})
        if request.url.path == "/api/v1/markets":
            assert request.url.params["searchTerm"] == "Gold"
            return httpx.Response(200, json={"markets": [{"epic": "GOLD"}]})
        raise AssertionError(request.url)

    client = CapitalComClient(
        api_key="k", identifier="u", password="p",
        client=_mocked_client(handler),
    )
    assert client.search_epic("Gold") == [{"epic": "GOLD"}]


def test_get_recent_prices_passes_resolution_and_max():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/session":
            return httpx.Response(200, headers={"CST": "c", "X-SECURITY-TOKEN": "s"})
        if request.url.path == "/api/v1/prices/GOLD":
            assert request.url.params["resolution"] == "MINUTE"
            assert request.url.params["max"] == "5"
            return httpx.Response(200, json={"prices": [{"snapshotTime": "2026-11-15T10:00:00"}]})
        raise AssertionError(request.url)

    client = CapitalComClient(
        api_key="k", identifier="u", password="p",
        client=_mocked_client(handler),
    )
    prices = client.get_recent_prices("GOLD", resolution="MINUTE", max_points=5)
    assert prices == [{"snapshotTime": "2026-11-15T10:00:00"}]


def test_close_logs_out_and_clears_the_session():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path == "/api/v1/session" and request.method == "POST":
            return httpx.Response(200, headers={"CST": "c", "X-SECURITY-TOKEN": "s"})
        if request.url.path == "/api/v1/session" and request.method == "DELETE":
            return httpx.Response(200, json={"status": "SUCCESS"})
        raise AssertionError(calls)

    client = CapitalComClient(
        api_key="k", identifier="u", password="p",
        client=_mocked_client(handler),
    )
    client._open_session()
    client.close()

    assert ("DELETE", "/api/v1/session") in calls
    assert client._session is None
