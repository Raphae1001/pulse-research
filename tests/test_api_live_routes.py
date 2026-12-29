from datetime import datetime, timedelta
from decimal import Decimal

import pyotp

from pulse.api.live_routes import ALERT_VALIDITY
from pulse.auth.security import clear_failed_attempts, hash_password
from pulse.db.models import Candle, MacroEvent, SignalState, TradeRecord, User
from pulse.live.config import LIVE_INSTRUMENTS_BY_NAME, RISK_LIMITS
from pulse.risk.sizing import size_position
from pulse.timeutil import utcnow

USERNAME = "test-live-routes-user"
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


def _paper_trade(
    session, *, instrument, ts, status="open", r_multiple_gross=None, direction="long",
    entry_price=Decimal("2000"), stop_distance=Decimal("1.0"), take_profit_r=Decimal("2.0"),
    signal_state=SignalState.BUY, created_at=None, entry_zone_low=None, entry_zone_high=None,
) -> TradeRecord:
    row = TradeRecord(
        mode="paper", instrument=instrument, strategy="trend_pullback", direction=direction,
        ts=ts, entry_price=entry_price, stop_distance=stop_distance,
        take_profit_r=take_profit_r, min_hold_until_ts=ts + timedelta(minutes=15),
        max_hold_until_ts=ts + timedelta(hours=4), signal_state=signal_state,
        rejection_reason=None, entry_zone_low=entry_zone_low, entry_zone_high=entry_zone_high,
        reason="test", status=status, r_multiple_gross=r_multiple_gross,
        created_at=created_at or utcnow(),
    )
    session.add(row)
    session.flush()
    return row


def test_dashboard_summary_requires_auth(client):
    assert client.get("/dashboard/summary").status_code == 401


def test_dashboard_summary_lists_both_live_instruments(session, client):
    _login(session, client)
    response = client.get("/dashboard/summary")
    assert response.status_code == 200
    body = response.json()
    assert body["paper_banner"] == "PAPER -- non valide"
    assert body["porte_a_passed"] is False
    by_instrument = {row["instrument"]: row for row in body["instruments"]}
    assert set(by_instrument) == {"XAUUSD", "NSXUSD"}
    assert by_instrument["XAUUSD"]["capital_independent"] is False
    assert by_instrument["NSXUSD"]["capital_independent"] is True
    assert by_instrument["NSXUSD"]["daily_pnl_ils_today"] is None


def test_dashboard_reports_an_open_position(session, client):
    _login(session, client)
    _paper_trade(session, instrument="XAUUSD", ts=utcnow() - timedelta(minutes=30))
    session.commit()
    body = client.get("/dashboard/summary").json()
    xau = next(row for row in body["instruments"] if row["instrument"] == "XAUUSD")
    assert xau["has_open_position"] is True
    assert xau["positions_opened_today"] == 1


def test_risk_center_requires_auth(client):
    assert client.get("/risk/center").status_code == 401


def test_risk_center_reports_the_configured_limits(session, client):
    _login(session, client)
    body = client.get("/risk/center").json()
    assert body["risk_limits"]["max_new_positions_per_day"] == 3
    assert body["risk_limits"]["max_stops_per_day"] == 2
    assert body["risk_limits"]["daily_loss_pause_ils"] == "200"
    assert {row["instrument"] for row in body["instruments"]} == {"XAUUSD", "NSXUSD"}


def test_list_signals_requires_auth(client):
    assert client.get("/signals").status_code == 401


def test_list_signals_filters_by_instrument_and_status(session, client):
    _login(session, client)
    now = utcnow()
    _paper_trade(session, instrument="XAUUSD", ts=now - timedelta(hours=1))
    _paper_trade(session, instrument="NSXUSD", ts=now - timedelta(hours=2))
    _paper_trade(
        session, instrument="XAUUSD", ts=now - timedelta(hours=3), status="closed",
        r_multiple_gross=Decimal("2.0"),
    )
    session.commit()

    all_signals = client.get("/signals").json()
    assert len(all_signals) == 3

    xau_only = client.get("/signals", params={"instrument": "XAUUSD"}).json()
    assert len(xau_only) == 2
    assert all(row["instrument"] == "XAUUSD" for row in xau_only)

    closed_only = client.get("/signals", params={"status": "closed"}).json()
    assert len(closed_only) == 1
    assert closed_only[0]["r_multiple_gross"] == "2.0000"


def test_list_signals_alert_format_for_a_real_contract_instrument(session, client):
    _login(session, client)
    now = utcnow()
    _paper_trade(
        session, instrument="XAUUSD", ts=now, direction="long",
        entry_price=Decimal("2000"), stop_distance=Decimal("1.0"), take_profit_r=Decimal("2.0"),
        entry_zone_low=Decimal("1999.5"), entry_zone_high=Decimal("2000.5"),
    )
    session.commit()

    body = client.get("/signals").json()[0]

    assert body["direction_label"] == "ACHETE"
    assert body["stop_price"] == "1999.00000"
    assert body["take_profit_price"] == "2002.00000"
    assert body["entry_zone_low"] == "1999.50000"
    assert body["entry_zone_high"] == "2000.50000"
    assert body["ml_confidence"] is None  # no model has scored this row

    config = LIVE_INSTRUMENTS_BY_NAME["XAUUSD"]
    expected = size_position(
        risk_limits=RISK_LIMITS, broker_config=config.broker_config,
        price_usd=Decimal("2000"), usd_to_ils=config.cost_model.usd_to_ils,
    )
    assert Decimal(body["size_oz"]) == expected.size_oz
    assert Decimal(body["stop_loss_ils"]) == expected.risk_ils.quantize(Decimal("0.01"))


def test_list_signals_alert_format_mirrors_for_a_short(session, client):
    _login(session, client)
    now = utcnow()
    _paper_trade(
        session, instrument="XAUUSD", ts=now, direction="short", signal_state=SignalState.SELL,
        entry_price=Decimal("2000"), stop_distance=Decimal("1.0"), take_profit_r=Decimal("2.0"),
    )
    session.commit()

    body = client.get("/signals").json()[0]

    assert body["direction_label"] == "VENDS"
    assert body["stop_price"] == "2001.00000"
    assert body["take_profit_price"] == "1998.00000"


def test_list_signals_omits_mise_fields_for_a_capital_independent_instrument(session, client):
    _login(session, client)
    now = utcnow()
    _paper_trade(session, instrument="NSXUSD", ts=now)
    session.commit()

    body = client.get("/signals").json()[0]

    assert body["size_oz"] is None
    assert body["stake_ils"] is None
    assert body["stop_loss_ils"] is None
    assert body["take_profit_gain_ils"] is None
    # Stop/TP price themselves are a pure function of entry_price/stop_distance,
    # independent of whether a real contract spec exists -- always available.
    assert body["stop_price"] is not None
    assert body["take_profit_price"] is not None


def test_list_signals_valid_until_is_created_at_plus_two_minutes(session, client):
    _login(session, client)
    now = utcnow()
    _paper_trade(session, instrument="XAUUSD", ts=now, created_at=now)
    session.commit()

    body = client.get("/signals").json()[0]

    created_at = datetime.fromisoformat(body["created_at"])
    valid_until = datetime.fromisoformat(body["valid_until"])
    assert valid_until - created_at == ALERT_VALIDITY


def test_list_signals_is_expired_only_applies_to_a_still_pending_candidate(session, client):
    _login(session, client)
    now = utcnow()
    long_ago = now - timedelta(hours=1)
    _paper_trade(
        session, instrument="XAUUSD", ts=long_ago, created_at=long_ago,
        signal_state=SignalState.CANDIDATE, status="pending",
    )
    _paper_trade(
        session, instrument="XAUUSD", ts=long_ago, created_at=long_ago,
        signal_state=SignalState.BUY,
    )
    session.commit()

    by_state = {row["signal_state"]: row for row in client.get("/signals").json()}

    assert by_state["CANDIDATE"]["is_expired"] is True
    # A confirmed BUY, however old, is never retroactively "expired" --
    # expiration is a pre-confirmation alert-display concept only.
    assert by_state["BUY"]["is_expired"] is False


def test_list_signals_respects_the_limit(session, client):
    _login(session, client)
    now = utcnow()
    for i in range(5):
        _paper_trade(session, instrument="XAUUSD", ts=now - timedelta(minutes=i))
    session.commit()

    limited = client.get("/signals", params={"limit": 2}).json()
    assert len(limited) == 2
    # Most recent first.
    assert limited[0]["ts"] > limited[1]["ts"]


def _candle(ts, price, *, instrument="XAUUSD", ask=None) -> Candle:
    return Candle(
        instrument=instrument, timeframe="M1", ts=ts,
        open_bid=price, high_bid=price, low_bid=price, close_bid=price,
        open_ask=ask, high_ask=ask, low_ask=ask, close_ask=ask,
        volume=Decimal("1"), spread=(ask - price) if ask is not None else None,
        source="test", source_version="test", ingested_at=utcnow(),
    )


def test_live_overview_requires_auth(client):
    assert client.get("/live/overview").status_code == 401


def test_live_overview_reports_unknown_feed_with_no_candles(session, client):
    _login(session, client)
    body = client.get("/live/overview").json()
    assert body["mode_banner"] == "PAPER -- non valide"
    by_instrument = {row["instrument"]: row for row in body["instruments"]}
    assert set(by_instrument) == {"XAUUSD", "NSXUSD"}
    assert by_instrument["XAUUSD"]["feed"]["state"] == "unknown"
    assert by_instrument["XAUUSD"]["quote"]["bid"] is None
    assert by_instrument["XAUUSD"]["current_signal"] is None
    assert by_instrument["XAUUSD"]["no_signal_reason"] is not None


def test_live_overview_reports_a_fresh_quote_and_spread(session, client):
    _login(session, client)
    now = utcnow()
    session.add(_candle(now - timedelta(minutes=1), Decimal("2000.00"), ask=Decimal("2000.75")))
    session.commit()

    body = client.get("/live/overview").json()
    quote = next(r for r in body["instruments"] if r["instrument"] == "XAUUSD")["quote"]
    feed = next(r for r in body["instruments"] if r["instrument"] == "XAUUSD")["feed"]

    assert quote["bid"] == "2000.00000"
    assert quote["ask"] == "2000.75000"
    assert feed["state"] == "ok"
    assert quote["quote_age_seconds"] < 120


def test_live_overview_reports_a_stale_feed(session, client):
    _login(session, client)
    now = utcnow()
    session.add(_candle(now - timedelta(minutes=30), Decimal("2000.00")))
    session.commit()

    body = client.get("/live/overview").json()
    xauusd = next(r for r in body["instruments"] if r["instrument"] == "XAUUSD")
    assert xauusd["feed"]["state"] == "stale"
    assert xauusd["no_signal_reason"] == "donnees perimees"


def test_live_overview_shows_the_current_pending_signal(session, client):
    _login(session, client)
    now = utcnow()
    _paper_trade(
        session, instrument="XAUUSD", ts=now, created_at=now,
        signal_state=SignalState.CANDIDATE, status="pending",
    )
    session.commit()

    body = client.get("/live/overview").json()
    xauusd = next(r for r in body["instruments"] if r["instrument"] == "XAUUSD")
    assert xauusd["current_signal"] is not None
    assert xauusd["current_signal"]["signal_state"] == "CANDIDATE"
    assert xauusd["no_signal_reason"] is None


def test_live_overview_shows_the_open_position_instead_of_a_signal(session, client):
    _login(session, client)
    now = utcnow()
    session.add(_candle(now - timedelta(minutes=1), Decimal("2005.00")))
    _paper_trade(
        session, instrument="XAUUSD", ts=now - timedelta(minutes=30),
        entry_price=Decimal("2000.00"), stop_distance=Decimal("2.0"),
        take_profit_r=Decimal("2.0"), status="open", signal_state=SignalState.BUY,
    )
    session.commit()

    body = client.get("/live/overview").json()
    xauusd = next(r for r in body["instruments"] if r["instrument"] == "XAUUSD")
    assert xauusd["current_signal"] is None
    assert xauusd["open_position"] is not None
    assert xauusd["open_position"]["entry_price"] == "2000.00000"
    assert xauusd["open_position"]["current_price"] == "2005.00000"
    assert xauusd["open_position"]["stop_price"] == "1998.00000"
    assert xauusd["open_position"]["take_profit_price"] == "2004.00000"
    assert xauusd["open_position"]["taken"] is None


def test_live_overview_lists_upcoming_macro_events_within_the_blackout_window(session, client):
    _login(session, client)
    now = utcnow()
    soon = now + timedelta(minutes=10)
    far = now + timedelta(hours=20)
    session.add_all(
        [
            MacroEvent(
                event_type="FOMC", occurred_at=soon, source="test", source_version="test",
                ingested_at=now,
            ),
            MacroEvent(
                event_type="NFP", occurred_at=far, source="test", source_version="test",
                ingested_at=now,
            ),
        ]
    )
    session.commit()

    body = client.get("/live/overview").json()
    events = {e["event_type"]: e for e in body["upcoming_macro_events"]}
    assert events["FOMC"]["in_blackout_window"] is True
    assert events["NFP"]["in_blackout_window"] is False


def test_set_signal_taken_toggles_the_flag(session, client):
    _login(session, client)
    now = utcnow()
    row = _paper_trade(session, instrument="XAUUSD", ts=now)
    session.commit()

    response = client.patch(f"/signals/{row.id}/taken", json={"taken": True})
    assert response.status_code == 200
    assert response.json()["id"] == row.id

    session.refresh(row)
    assert row.taken is True


def test_set_signal_taken_404s_for_an_unknown_signal(session, client):
    _login(session, client)
    assert client.patch("/signals/999999/taken", json={"taken": False}).status_code == 404
