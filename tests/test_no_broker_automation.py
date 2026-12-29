"""PULSE never places an order: any real trade is made by hand, at the
broker. That is a standing architectural invariant, not a one-off check:
this scans every module in `src/pulse` for a function or method shaped
like an order-placing/modifying/closing action, so a future change that
adds one fails the tests immediately instead of being caught by code
review alone.

`pulse.live.paper.update_open_trades[_over_bars]` (incrementally
resolving a PAPER trade's own TP/SL/time outcome from real bars) and
`pulse.api.journal_routes.close_journal_trade` (the user typing in
their own already-executed fill) are deliberately excluded by file, not
by a name-based carve-out: they are PULSE's own bookkeeping, never a call
to a broker, and no plausible renaming of them should be able to slip
past this guard the way a narrower, name-based exclusion could.
"""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "pulse"

# Files that legitimately update PULSE's own `trades` rows -- paper
# tracking and the user's manual journal -- never a broker. Excluded
# by path so a future rename inside them can't accidentally dodge the
# pattern below by coincidence; anything matching outside these files
# is a real finding.
SAFE_FILES = {"live/paper.py", "api/journal_routes.py"}

_ACTION_VERBS = "place|submit|send|execute|cancel|modify|open|close|fill"
# Catches verb-then-noun ("place_order", "close_trade") and
# noun-then-verb ("order_cancel", "trade_execute") function names
# against both "order" and "trade" as the object -- "order" never
# collides with PULSE's own vocabulary; "trade" does (paper/journal
# bookkeeping genuinely opens/closes/updates "trades"), which is why
# SAFE_FILES exists rather than trying to exclude by name.
FORBIDDEN_DEF_PATTERN = re.compile(
    rf"^\s*(?:async\s+)?def\s+(\w*(?:{_ACTION_VERBS})_?(?:order|trade)\w*"
    rf"|\w*(?:order|trade)_?(?:{_ACTION_VERBS})\w*)\s*\(",
    re.IGNORECASE | re.MULTILINE,
)

# If code ever DID place a real order, it would have to send it over the
# network, whatever the function sending it is called. This is the
# structural backstop behind the name-pattern check above. (`router.post`
# declares one of PULSE's own routes; it sends nothing.)
WRITE_REQUEST_PATTERN = re.compile(r"(?<!router)\.(?:post|put|patch|request)\(\s*([^\s,)]*)")


def test_no_function_anywhere_places_modifies_or_cancels_a_broker_order():
    offenders: dict[str, list[str]] = {}
    for path in SRC.rglob("*.py"):
        rel = str(path.relative_to(SRC))
        if rel in SAFE_FILES:
            continue
        hits = [m.group(1) for m in FORBIDDEN_DEF_PATTERN.finditer(path.read_text())]
        if hits:
            offenders[str(path.relative_to(SRC.parent.parent))] = hits
    assert offenders == {}, f"found order/trade-action-shaped function(s): {offenders}"


def test_the_only_write_request_opens_the_read_only_session():
    """See test_capital_com_read_only.py for what that session is for."""
    found = {
        (str(path.relative_to(SRC)), target)
        for path in SRC.rglob("*.py")
        for target in WRITE_REQUEST_PATTERN.findall(path.read_text())
    }
    assert found == {("marketdata/capital_com.py", "SESSION_PATH")}


def test_broker_config_has_no_api_credentials_field():
    """broker_config.py models only read-only contract/spread/trading-hours
    specs written down by hand, never anything that could authenticate a
    write.
    """
    text = (SRC / "broker_config.py").read_text()
    for forbidden in ("api_key", "api_secret", "access_token", "session_token", "password"):
        assert forbidden not in text.lower()
