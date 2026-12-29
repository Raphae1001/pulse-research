import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pandas as pd
from sqlalchemy import select

from pulse.broker_config import load_broker_config
from pulse.db.models import Candle, MacroEvent, SignalState, TradeRecord
from pulse.live import engine as live_engine
from pulse.live.engine import (
    LiveInstrumentConfig,
    _confirm_pending_candidates,
    _entry_zone,
    _process_candidates,
    _risk_gate,
    _trim_to_closed_bars,
    is_feed_stale,
    run_live_cycle,
)
from pulse.risk.limits import RiskLimits
from pulse.strategy.costs import CostModel
from pulse.strategy.signals import CandidateSignal
from pulse.timeutil import utcnow

INSTRUMENT = "XAUUSD"
TZ_NAME = "Asia/Jerusalem"
BROKER_CONFIG = load_broker_config()
COST_MODEL = CostModel.from_broker_config(BROKER_CONFIG)


def _grid_floor(ts: datetime, bar_minutes: int = 5) -> datetime:
    """Floors `ts` to the absolute UTC 5-min grid aggregate_range's
    resample buckets on -- anchoring test windows to this (rather than
    an arbitrary offset from `utcnow()`) makes the resulting M5 bar's
    own staleness-vs-now deterministic (always in [bar_minutes, 2 *
    bar_minutes) ), immune to where "now" happens to fall within its
    own bucket at test-run time.
    """
    floored_minute = ts.minute - (ts.minute % bar_minutes)
    return ts.replace(minute=floored_minute, second=0, microsecond=0)


def _config(
    *, capital_independent: bool = False, capital_epic: str | None = None
) -> LiveInstrumentConfig:
    return LiveInstrumentConfig(
        instrument=INSTRUMENT, yahoo_symbol="GC=F", broker_config=BROKER_CONFIG,
        cost_model=COST_MODEL, capital_independent=capital_independent, tz_name=TZ_NAME,
        capital_epic=capital_epic,
    )


def _candidate(ts: datetime, *, stop_distance: float = 1.0) -> CandidateSignal:
    return CandidateSignal(
        ts=ts, strategy="trend_pullback", direction="long",
        entry_price=2000.0, stop_distance=stop_distance, reason="test",
    )


def _trade(
    session, *, ts, signal_state=SignalState.BUY, status="open", stop_distance=Decimal("1.0"),
    outcome=None,
):
    row = TradeRecord(
        mode="paper", instrument=INSTRUMENT, strategy="trend_pullback", direction="long",
        ts=ts, entry_price=Decimal("2000"), stop_distance=stop_distance,
        take_profit_r=Decimal("2.0"), min_hold_until_ts=ts + timedelta(minutes=15),
        max_hold_until_ts=ts + timedelta(hours=4), signal_state=signal_state,
        rejection_reason=None, reason="test", status=status, outcome=outcome,
        created_at=utcnow(),
    )
    session.add(row)
    session.flush()
    return row


class TestTrimToClosedBars:
    def test_drops_the_still_forming_bucket(self):
        now = datetime(2026, 1, 5, 10, 7, tzinfo=UTC)  # inside the 10:05-10:10 M5 bucket
        idx = pd.date_range("2026-01-05 09:50", "2026-01-05 10:05", freq="5min", tz="UTC")
        df = pd.DataFrame({"close": range(len(idx))}, index=idx)
        trimmed = _trim_to_closed_bars(df, now, 5)
        assert trimmed.index.max() == datetime(2026, 1, 5, 10, 0, tzinfo=UTC)

    def test_empty_frame_stays_empty(self):
        df = pd.DataFrame(columns=["close"])
        assert _trim_to_closed_bars(df, datetime(2026, 1, 5, tzinfo=UTC), 5).empty


class TestIsFeedStale:
    """WAIT if data is more than MAX_STALE_BARS (2) M5 bars behind."""

    def test_fresh_bar_is_not_stale(self):
        now = datetime(2026, 1, 5, 10, 7, tzinfo=UTC)
        latest_bar = datetime(2026, 1, 5, 10, 5, tzinfo=UTC)  # 2 minutes old
        assert is_feed_stale(latest_bar, now) is False

    def test_exactly_at_the_threshold_is_not_yet_stale(self):
        now = datetime(2026, 1, 5, 10, 10, tzinfo=UTC)
        threshold_minutes = live_engine.MAX_STALE_BARS * live_engine.BAR_MINUTES
        latest_bar = now - timedelta(minutes=threshold_minutes)
        assert is_feed_stale(latest_bar, now) is False

    def test_just_past_the_threshold_is_stale(self):
        now = datetime(2026, 1, 5, 10, 10, tzinfo=UTC)
        threshold_minutes = live_engine.MAX_STALE_BARS * live_engine.BAR_MINUTES
        latest_bar = now - timedelta(minutes=threshold_minutes + 1)
        assert is_feed_stale(latest_bar, now) is True

    def test_a_feed_delayed_like_yahoos_real_futures_feed_is_stale(self):
        # Measured 2026-11-12: GC=F/NQ=F run ~10 minutes behind real time.
        # Bars are stamped at their OPEN and only closed bars are kept, so
        # a live feed's newest bar is 5-10 min old; with a 10 min delay
        # the newest closed bar (open 09:55) is 15 min old at 10:10.
        now = datetime(2026, 1, 5, 10, 10, tzinfo=UTC)
        delayed_view = now - timedelta(minutes=10)  # what the feed shows as "now"
        latest_closed_bar = delayed_view - timedelta(minutes=5)
        assert is_feed_stale(latest_closed_bar, now) is True

    def test_a_live_feed_newest_closed_bar_is_never_stale(self):
        # No delay: newest closed bar is 5-10 min old (open stamp), must pass.
        now = datetime(2026, 1, 5, 10, 9, 59, tzinfo=UTC)
        latest_closed_bar = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
        assert is_feed_stale(latest_closed_bar, now) is False


class TestRiskGate:
    def _gate(self, session, candidate, *, config=None, risk_limits=None, macro_events=None):
        return _risk_gate(
            session, candidate, now=candidate.ts, config=config or _config(),
            risk_limits=risk_limits or RiskLimits(), macro_events=macro_events or [],
        )

    def test_accepts_a_clean_candidate(self, session):
        ts = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
        accepted, reason = self._gate(session, _candidate(ts))
        assert (accepted, reason) == (True, None)

    def test_rejects_when_a_position_is_already_open(self, session):
        ts = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
        _trade(session, ts=ts - timedelta(hours=1))
        accepted, reason = self._gate(session, _candidate(ts))
        assert (accepted, reason) == (False, "position_already_open")

    def test_rejects_when_daily_paused_on_max_stops(self, session):
        ts = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
        limits = RiskLimits(max_new_positions_per_day=10, max_stops_per_day=2)
        for i in range(2):
            row = _trade(session, ts=ts - timedelta(hours=i + 1), status="closed", outcome="sl")
            row.r_multiple_gross = Decimal("-1.0")
        session.flush()

        accepted, reason = self._gate(session, _candidate(ts), risk_limits=limits)
        assert (accepted, reason) == (False, "daily_loss_paused")

    def test_capital_independent_skips_the_daily_pause(self, session):
        ts = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
        limits = RiskLimits(max_new_positions_per_day=10, max_stops_per_day=2)
        for i in range(2):
            row = _trade(session, ts=ts - timedelta(hours=i + 1), status="closed", outcome="sl")
            row.r_multiple_gross = Decimal("-1.0")
        session.flush()

        accepted, reason = self._gate(
            session, _candidate(ts), risk_limits=limits, config=_config(capital_independent=True)
        )
        assert (accepted, reason) == (True, None)

    def test_rejects_within_the_macro_blackout(self, session):
        event = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
        candidate_ts = event + timedelta(minutes=10)  # inside the default 15min blackout
        accepted, reason = self._gate(session, _candidate(candidate_ts), macro_events=[event])
        assert (accepted, reason) == (False, "macro_blackout")

    def test_accepts_just_outside_the_macro_blackout(self, session):
        event = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
        candidate_ts = event + timedelta(minutes=20)  # clears the 15min blackout boundary
        accepted, reason = self._gate(session, _candidate(candidate_ts), macro_events=[event])
        assert (accepted, reason) == (True, None)

    def test_rejects_when_the_days_position_cap_is_reached(self, session):
        ts = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
        limits = RiskLimits(max_new_positions_per_day=1)
        _trade(session, ts=ts - timedelta(hours=1), status="closed")
        accepted, reason = self._gate(session, _candidate(ts), risk_limits=limits)
        assert (accepted, reason) == (False, "max_positions_per_day")

    def test_candidate_stop_distance_never_affects_the_gate(self, session):
        # Sizing is fixed (always the broker's minimum size at a fixed
        # mise-based stop), so a candidate's own reported stop_distance --
        # however wide -- can no longer get a signal rejected the way the
        # old capital-relative sizing could.
        ts = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
        accepted, reason = self._gate(session, _candidate(ts, stop_distance=1_000_000.0))
        assert (accepted, reason) == (True, None)


def _trigger(ts_list, price: float = 2000.0) -> pd.DataFrame:
    idx = pd.DatetimeIndex(ts_list)
    return pd.DataFrame({"open": price, "high": price, "low": price, "close": price}, index=idx)


class TestExecutionDelayAndPendingCandidates:
    """A candidate with no next-bar execution price yet becomes a `pending`
    CANDIDATE alert instead of being priced on the spot; it is always
    confirmed into BUY/SELL/REJECT once that next bar exists, never left as
    a real EXPIRED outcome in paper mode.
    """

    def test_candidate_on_the_newest_bar_becomes_a_pending_alert(self, session):
        ts0 = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
        bars = [ts0, ts0 + timedelta(minutes=5)]
        trigger = _trigger(bars)
        spread = pd.Series(0.5, index=trigger.index)
        candidate = _candidate(bars[-1])  # fires on the LAST available bar

        events = _process_candidates(
            session, [candidate], trigger_mid=trigger, trigger_spread=spread,
            config=_config(), risk_limits=RiskLimits(), macro_events=[], now=bars[-1],
        )

        assert len(events) == 1
        assert events[0].signal_state == SignalState.CANDIDATE
        row = session.scalar(select(TradeRecord).where(TradeRecord.instrument == INSTRUMENT))
        assert row.status == "pending"
        assert row.signal_state == SignalState.CANDIDATE
        assert row.entry_zone_low < Decimal(str(candidate.entry_price)) < row.entry_zone_high

    def test_pending_candidate_confirms_once_the_next_bar_exists(self, session):
        ts0 = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
        bars = [ts0, ts0 + timedelta(minutes=5)]
        trigger = _trigger(bars)
        spread = pd.Series(0.5, index=trigger.index)
        candidate = _candidate(bars[-1])
        _process_candidates(
            session, [candidate], trigger_mid=trigger, trigger_spread=spread,
            config=_config(), risk_limits=RiskLimits(), macro_events=[], now=bars[-1],
        )

        extended = _trigger([*bars, bars[-1] + timedelta(minutes=5)])
        events = _confirm_pending_candidates(
            session, extended, config=_config(), risk_limits=RiskLimits(), macro_events=[],
            now=bars[-1] + timedelta(minutes=5),
        )

        assert len(events) == 1
        assert events[0].signal_state in (SignalState.BUY, SignalState.SELL)
        row = session.scalar(select(TradeRecord).where(TradeRecord.instrument == INSTRUMENT))
        assert row.status == "open"
        assert row.signal_state in (SignalState.BUY, SignalState.SELL)
        # Real, execution-price-based stop/TP replaced the provisional
        # placeholder written while pending.
        assert row.entry_price != Decimal(str(candidate.entry_price))

    def test_pending_candidate_stays_pending_without_its_next_bar(self, session):
        ts0 = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
        bars = [ts0, ts0 + timedelta(minutes=5)]
        trigger = _trigger(bars)
        spread = pd.Series(0.5, index=trigger.index)
        candidate = _candidate(bars[-1])
        _process_candidates(
            session, [candidate], trigger_mid=trigger, trigger_spread=spread,
            config=_config(), risk_limits=RiskLimits(), macro_events=[], now=bars[-1],
        )

        events = _confirm_pending_candidates(
            session, trigger, config=_config(), risk_limits=RiskLimits(), macro_events=[],
            now=bars[-1],
        )

        assert events == []
        row = session.scalar(select(TradeRecord).where(TradeRecord.instrument == INSTRUMENT))
        assert row.status == "pending"

    def test_pending_candidate_is_excluded_from_has_open_position(self, session):
        ts0 = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
        bars = [ts0, ts0 + timedelta(minutes=5)]
        trigger = _trigger(bars)
        spread = pd.Series(0.5, index=trigger.index)
        candidate = _candidate(bars[-1])
        _process_candidates(
            session, [candidate], trigger_mid=trigger, trigger_spread=spread,
            config=_config(), risk_limits=RiskLimits(), macro_events=[], now=bars[-1],
        )

        from pulse.live.risk_state import has_open_position

        assert has_open_position(session, INSTRUMENT) is False

    def test_entry_zone_spans_the_observed_spread_around_the_signal_price(self):
        ts = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
        candidate = _candidate(ts)
        spread = pd.Series({ts: 1.0})

        low, high = _entry_zone(candidate, spread, _config())

        assert high - low == Decimal("1.0")
        assert low < Decimal(str(candidate.entry_price)) < high


def _m1_row(ts, price) -> dict:
    return {
        "instrument": INSTRUMENT, "timeframe": "M1", "ts": ts,
        "open_bid": Decimal(str(price)), "high_bid": Decimal(str(price)),
        "low_bid": Decimal(str(price)), "close_bid": Decimal(str(price)),
        "open_ask": None, "high_ask": None, "low_ask": None, "close_ask": None,
        "volume": Decimal("1"), "spread": None,
        "source": "test_seed", "source_version": "test", "ingested_at": utcnow(),
    }


def _empty_chart_payload() -> dict:
    return {
        "chart": {
            "result": [
                {"timestamp": [], "indicators": {"quote": [{"open": [], "high": [], "low": [],
                                                              "close": [], "volume": []}]}}
            ],
            "error": None,
        }
    }


def test_run_live_cycle_opens_and_tracks_a_macro_mean_reversion_candidate(session):
    now = utcnow()
    window_end = _grid_floor(now) - timedelta(minutes=5)  # last closed bar, always fresh enough
    window_start = window_end - timedelta(hours=4)
    event_ts = window_end - timedelta(hours=2)
    # The move happens strictly AFTER the event bar (so price_at_event
    # stays at the pre-event level) but well before entry_ts = event_ts
    # + 20min (so price_at_entry has already settled at the new level),
    # with enough margin either side to be immune to M5 bucket rounding.
    jump_ts = event_ts + timedelta(minutes=12)

    bars = pd.date_range(window_start, window_end, freq="5min")
    rows = [
        _m1_row(ts.to_pydatetime(), 2000.0 if ts < jump_ts else 2008.0) for ts in bars
    ]
    session.execute(Candle.__table__.insert(), rows)
    session.add(
        MacroEvent(
            event_type="FOMC", occurred_at=event_ts, source="test", source_version="test",
            ingested_at=now,
        )
    )
    session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(_empty_chart_payload()))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = run_live_cycle(session, _config(), risk_limits=RiskLimits(), client=client)

    assert result.feed_state == "ok"
    macro_trade = session.scalar(
        select(TradeRecord).where(
            TradeRecord.instrument == INSTRUMENT,
            TradeRecord.strategy == "hyp_macro_mean_reversion",
        )
    )
    assert macro_trade is not None
    assert macro_trade.mode == "paper"
    assert any(e.strategy == "hyp_macro_mean_reversion" for e in result.events)


def test_run_live_cycle_is_idempotent_across_two_calls(session):
    now = utcnow()
    window_end = _grid_floor(now) - timedelta(minutes=5)
    window_start = window_end - timedelta(hours=4)
    event_ts = window_end - timedelta(hours=2)
    jump_ts = event_ts + timedelta(minutes=12)

    bars = pd.date_range(window_start, window_end, freq="5min")
    rows = [
        _m1_row(ts.to_pydatetime(), 2000.0 if ts < jump_ts else 2008.0) for ts in bars
    ]
    session.execute(Candle.__table__.insert(), rows)
    session.add(
        MacroEvent(
            event_type="FOMC", occurred_at=event_ts, source="test", source_version="test",
            ingested_at=now,
        )
    )
    session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(_empty_chart_payload()))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    run_live_cycle(session, _config(), risk_limits=RiskLimits(), client=client)
    run_live_cycle(session, _config(), risk_limits=RiskLimits(), client=client)

    macro_trades = session.scalars(
        select(TradeRecord).where(
            TradeRecord.instrument == INSTRUMENT,
            TradeRecord.strategy == "hyp_macro_mean_reversion",
        )
    ).all()
    assert len(macro_trades) == 1


def _capital_price_point(ts: datetime, price: float) -> dict:
    return {
        "snapshotTimeUTC": ts.strftime("%Y-%m-%dT%H:%M:%S"),
        "openPrice": {"bid": price, "ask": price + 0.2},
        "highPrice": {"bid": price, "ask": price + 0.2},
        "lowPrice": {"bid": price, "ask": price + 0.2},
        "closePrice": {"bid": price, "ask": price + 0.2},
        "lastTradedVolume": 1,
    }


class _StubCapitalClient:
    def __init__(self, prices: list[dict] | None = None, *, raises: bool = False):
        self._prices = prices or []
        self._raises = raises

    def get_recent_prices(self, epic: str, *, resolution: str, max_points: int) -> list[dict]:
        if self._raises:
            raise RuntimeError("simulated Capital.com outage")
        return self._prices


def _seeded_history(session, *, now) -> datetime:
    window_end = _grid_floor(now) - timedelta(minutes=5)
    window_start = window_end - timedelta(hours=4)
    bars = pd.date_range(window_start, window_end, freq="5min")
    rows = [_m1_row(ts.to_pydatetime(), 2000.0) for ts in bars]
    session.execute(Candle.__table__.insert(), rows)
    session.commit()
    return window_end


def test_run_live_cycle_uses_capital_com_when_configured_and_available(session):
    now = utcnow()
    window_end = _grid_floor(now) - timedelta(minutes=5)
    window_start = window_end - timedelta(hours=4)
    # Seed everything up to (but not including) the final bar -- that
    # last one only exists via the Capital.com stub below, so finding
    # it afterwards actually proves this code path wrote it.
    bars = pd.date_range(window_start, window_end - timedelta(minutes=5), freq="5min")
    session.execute(Candle.__table__.insert(), [_m1_row(ts.to_pydatetime(), 2000.0) for ts in bars])
    session.commit()

    capital_client = _StubCapitalClient([_capital_price_point(window_end, 2000.0)])
    config = _config(capital_epic="GOLD")
    result = run_live_cycle(
        session, config, risk_limits=RiskLimits(), capital_client=capital_client
    )

    assert result.feed_source == "capital_com"
    row = session.scalar(
        select(Candle).where(
            Candle.instrument == INSTRUMENT, Candle.timeframe == "M1",
            Candle.source == "capital_com_live_m1",
        )
    )
    assert row is not None
    assert row.close_ask is not None  # real observed ask, unlike the Yahoo fallback path


def test_run_live_cycle_falls_back_to_yahoo_when_capital_com_fails(session):
    now = utcnow()
    _seeded_history(session, now=now)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(_empty_chart_payload()))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    capital_client = _StubCapitalClient(raises=True)
    config = _config(capital_epic="GOLD")
    result = run_live_cycle(
        session, config, risk_limits=RiskLimits(), client=client, capital_client=capital_client
    )

    assert result.feed_source == "yahoo_fallback"
    assert result.feed_state == "ok"  # a Capital.com outage never stops the cycle


def test_run_live_cycle_falls_back_to_yahoo_when_instrument_has_no_capital_epic(session):
    now = utcnow()
    _seeded_history(session, now=now)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(_empty_chart_payload()))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    # capital_client is configured, but this instrument has no epic yet.
    capital_client = _StubCapitalClient([_capital_price_point(now, 2000.0)])
    config = _config(capital_epic=None)
    result = run_live_cycle(
        session, config, risk_limits=RiskLimits(), client=client, capital_client=capital_client
    )

    assert result.feed_source == "yahoo_fallback"


class _FakeShadowPrediction:
    def __init__(self, probability: float):
        self.probability = probability


class _FakeShadowModel:
    """Scores every row with a fixed confidence -- only used to prove
    the wiring (TradeRecord.ml_confidence set, never consulted by the
    Risk Engine), not to test any real model's own predictions."""

    def predict(self, X):
        return [_FakeShadowPrediction(0.6321) for _ in range(len(X))]


def test_run_live_cycle_records_ml_confidence_when_a_shadow_model_is_loaded(session, monkeypatch):
    from pulse.ml.shadow import ShadowModel

    now = utcnow()
    window_end = _grid_floor(now) - timedelta(minutes=5)
    window_start = window_end - timedelta(hours=4)
    event_ts = window_end - timedelta(hours=2)
    jump_ts = event_ts + timedelta(minutes=12)

    bars = pd.date_range(window_start, window_end, freq="5min")
    rows = [_m1_row(ts.to_pydatetime(), 2000.0 if ts < jump_ts else 2008.0) for ts in bars]
    session.execute(Candle.__table__.insert(), rows)
    session.add(
        MacroEvent(
            event_type="FOMC", occurred_at=event_ts, source="test", source_version="test",
            ingested_at=now,
        )
    )
    session.commit()

    fake_shadow = ShadowModel(
        model=_FakeShadowModel(), feature_columns=["ctx_hour_utc"], instrument=INSTRUMENT,
        trained_through="2026-11-01", k=25,
    )
    monkeypatch.setattr(live_engine, "load_shadow_model", lambda instrument: fake_shadow)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(_empty_chart_payload()))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    run_live_cycle(session, _config(), risk_limits=RiskLimits(), client=client)

    macro_trade = session.scalar(
        select(TradeRecord).where(
            TradeRecord.instrument == INSTRUMENT,
            TradeRecord.strategy == "hyp_macro_mean_reversion",
        )
    )
    assert macro_trade is not None
    assert macro_trade.ml_confidence == Decimal("0.6321")


def test_run_live_cycle_leaves_ml_confidence_null_with_no_shadow_model(session, monkeypatch):
    monkeypatch.setattr(live_engine, "load_shadow_model", lambda instrument: None)

    now = utcnow()
    window_end = _grid_floor(now) - timedelta(minutes=5)
    window_start = window_end - timedelta(hours=4)
    event_ts = window_end - timedelta(hours=2)
    jump_ts = event_ts + timedelta(minutes=12)

    bars = pd.date_range(window_start, window_end, freq="5min")
    rows = [_m1_row(ts.to_pydatetime(), 2000.0 if ts < jump_ts else 2008.0) for ts in bars]
    session.execute(Candle.__table__.insert(), rows)
    session.add(
        MacroEvent(
            event_type="FOMC", occurred_at=event_ts, source="test", source_version="test",
            ingested_at=now,
        )
    )
    session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(_empty_chart_payload()))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    run_live_cycle(session, _config(), risk_limits=RiskLimits(), client=client)

    macro_trade = session.scalar(
        select(TradeRecord).where(
            TradeRecord.instrument == INSTRUMENT,
            TradeRecord.strategy == "hyp_macro_mean_reversion",
        )
    )
    assert macro_trade is not None
    assert macro_trade.ml_confidence is None
