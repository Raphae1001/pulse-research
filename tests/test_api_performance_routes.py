from datetime import timedelta
from decimal import Decimal

import pyotp

from pulse.auth.security import clear_failed_attempts, hash_password
from pulse.db.models import SignalState, TradeRecord, User
from pulse.timeutil import utcnow

USERNAME = "test-performance-routes-user"
PASSWORD = "correct horse battery staple"


def _login(session, client) -> None:
    secret = pyotp.random_base32()
    session.add(
        User(
            username=USERNAME, password_hash=hash_password(PASSWORD), totp_secret=secret,
            created_at=utcnow(),
        )
    )
    session.commit()
    clear_failed_attempts(USERNAME)
    code = pyotp.TOTP(secret).now()
    response = client.post(
        "/auth/login", json={"username": USERNAME, "password": PASSWORD, "totp_code": code}
    )
    assert response.status_code == 200


def _closed_paper_trade(
    session, *, ts, outcome, r_multiple_gross, signal_state=SignalState.BUY,
) -> TradeRecord:
    row = TradeRecord(
        mode="paper", instrument="XAUUSD", strategy="trend_pullback", direction="long",
        ts=ts, entry_price=Decimal("2000"), stop_distance=Decimal("1.0"),
        take_profit_r=Decimal("2.0"), min_hold_until_ts=ts + timedelta(minutes=15),
        max_hold_until_ts=ts + timedelta(hours=4), signal_state=signal_state,
        rejection_reason="max_positions_per_day" if signal_state == SignalState.REJECT else None,
        reason="test", status="closed", outcome=outcome,
        exit_ts=ts + timedelta(hours=1), r_multiple_gross=r_multiple_gross, created_at=ts,
    )
    session.add(row)
    session.flush()
    return row


def test_requires_auth(client):
    response = client.get("/performance/summary")
    assert response.status_code == 401


def test_summary_with_no_paper_trades_yet(session, client):
    _login(session, client)

    response = client.get("/performance/summary")

    assert response.status_code == 200
    body = response.json()
    assert body["model_promoted"] is False
    assert body["reference_validation"]["n_trades"] == 3395
    assert body["reference_holdout"]["note"].startswith("Holdout deja consomme")
    assert body["paper_live"]["n_trades_closed"] == 0
    assert body["paper_live"]["n_trades_target"] == 300
    assert body["paper_live"]["win_rate_pct"] is None
    assert body["paper_live"]["weekly"] == []


def test_summary_aggregates_closed_paper_trades_only(session, client):
    _login(session, client)
    now = utcnow()
    _closed_paper_trade(session, ts=now, outcome="tp", r_multiple_gross=Decimal("2.0"))
    _closed_paper_trade(session, ts=now, outcome="sl", r_multiple_gross=Decimal("-1.0"))
    # open trade -- must not be counted
    open_row = TradeRecord(
        mode="paper", instrument="XAUUSD", strategy="trend_pullback", direction="long",
        ts=now, entry_price=Decimal("2000"), stop_distance=Decimal("1.0"),
        take_profit_r=Decimal("2.0"), min_hold_until_ts=now + timedelta(minutes=15),
        max_hold_until_ts=now + timedelta(hours=4), signal_state=SignalState.BUY,
        rejection_reason=None, reason="test", status="open", created_at=now,
    )
    session.add(open_row)
    session.commit()

    response = client.get("/performance/summary")

    assert response.status_code == 200
    paper_live = response.json()["paper_live"]
    assert paper_live["n_trades_closed"] == 2
    assert paper_live["win_rate_pct"] == 50.0
    assert paper_live["expectancy_r"] == 0.5
    assert len(paper_live["weekly"]) == 1
    assert paper_live["weekly"][0]["n_trades"] == 2


def test_rejected_candidates_never_count_towards_paper_live_performance(session, client):
    _login(session, client)
    now = utcnow()
    _closed_paper_trade(session, ts=now, outcome="tp", r_multiple_gross=Decimal("2.0"))
    # a REJECT row is tracked to its would-have-been outcome too, but it
    # was never actually recommended -- it must not pollute the live performance
    # claim with signals the Risk Engine blocked.
    for _ in range(10):
        _closed_paper_trade(
            session, ts=now, outcome="sl", r_multiple_gross=Decimal("-1.0"),
            signal_state=SignalState.REJECT,
        )
    session.commit()

    response = client.get("/performance/summary")

    assert response.status_code == 200
    paper_live = response.json()["paper_live"]
    assert paper_live["n_trades_closed"] == 1
    assert paper_live["win_rate_pct"] == 100.0
    assert paper_live["expectancy_r"] == 2.0
