from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

import pandas as pd

from pulse.db.models import SignalState
from pulse.live.paper import (
    confirm_pending_candidate,
    open_candidate_exists,
    open_paper_trade,
    open_pending_candidate,
    pending_candidates,
    update_open_trades,
    update_open_trades_over_bars,
)
from pulse.risk.limits import RiskLimits
from pulse.strategy.signals import CandidateSignal

INSTRUMENT = "XAUUSD"
ENTRY_TS = datetime(2026, 1, 2, 10, 0, tzinfo=UTC)
BAR_MINUTES = 5


def _candidate(direction="long", stop_distance=1.0) -> CandidateSignal:
    return CandidateSignal(
        ts=ENTRY_TS, strategy="trend_pullback", direction=direction,
        entry_price=2000.0, stop_distance=stop_distance, reason="test",
    )


def _open(session, *, direction="long", accepted=True, stop_distance=1.0) -> int:
    if accepted:
        signal_state = SignalState.BUY if direction == "long" else SignalState.SELL
        rejection_reason = None
    else:
        signal_state = SignalState.REJECT
        rejection_reason = "daily_loss_locked"
    row = open_paper_trade(
        session, _candidate(direction=direction, stop_distance=stop_distance),
        instrument=INSTRUMENT, risk_limits=RiskLimits(), bar_minutes=BAR_MINUTES,
        tz_name="Asia/Jerusalem", no_overnight_cutoff=time(23, 30),
        signal_state=signal_state, rejection_reason=rejection_reason,
        stop_distance=Decimal(str(stop_distance)),
    )
    return row.id


def test_sl_resolves_immediately_even_before_min_hold(session):
    trade_id = _open(session)
    # 1 bar after entry (5 min), well before the 15-min min hold -- but
    # SL is always live, per label_triple_barrier's own rule.
    bar_ts = ENTRY_TS + timedelta(minutes=BAR_MINUTES)
    closed = update_open_trades(
        session, INSTRUMENT, bar_ts, bar_high=2000.5, bar_low=1998.5, bar_close=1999.0
    )
    assert len(closed) == 1
    assert closed[0].id == trade_id
    assert closed[0].outcome == "sl"
    assert closed[0].r_multiple_gross == Decimal("-1.0")


def test_tp_does_not_resolve_before_min_hold_elapses(session):
    _open(session)
    bar_ts = ENTRY_TS + timedelta(minutes=BAR_MINUTES)  # still inside the 15min min hold
    closed = update_open_trades(
        session, INSTRUMENT, bar_ts, bar_high=2005.0, bar_low=1999.9, bar_close=2004.0
    )
    assert closed == []  # TP touched, but too early to count


def test_tp_resolves_once_min_hold_has_elapsed(session):
    trade_id = _open(session)
    # 15 min later: min_hold_until_ts (entry + ceil(15/5)*5 = +15min) has passed.
    bar_ts = ENTRY_TS + timedelta(minutes=15)
    closed = update_open_trades(
        session, INSTRUMENT, bar_ts, bar_high=2005.0, bar_low=1999.9, bar_close=2004.0
    )
    assert len(closed) == 1
    assert closed[0].id == trade_id
    assert closed[0].outcome == "tp"
    assert closed[0].r_multiple_gross == Decimal("2.0")


def test_a_bar_touching_both_barriers_resolves_as_sl(session):
    _open(session)
    bar_ts = ENTRY_TS + timedelta(minutes=15)
    closed = update_open_trades(
        session, INSTRUMENT, bar_ts, bar_high=2005.0, bar_low=1998.0, bar_close=2001.0
    )
    assert closed[0].outcome == "sl"


def test_time_barrier_closes_at_the_deadline_with_the_current_close(session):
    _open(session)
    deadline = ENTRY_TS + timedelta(minutes=BAR_MINUTES * 48)  # default max_bars=48
    closed = update_open_trades(
        session, INSTRUMENT, deadline, bar_high=2001.0, bar_low=1999.5, bar_close=2000.6
    )
    assert len(closed) == 1
    assert closed[0].outcome == "time"
    assert closed[0].exit_price == Decimal("2000.6")
    assert closed[0].r_multiple_gross == Decimal("0.6000")


def test_a_bar_at_or_before_entry_never_resolves_a_trade(session):
    _open(session)
    closed = update_open_trades(
        session, INSTRUMENT, ENTRY_TS, bar_high=3000.0, bar_low=1.0, bar_close=2000.0
    )
    assert closed == []


def test_short_direction_sl_and_tp_are_mirrored(session):
    trade_id = _open(session, direction="short")
    bar_ts = ENTRY_TS + timedelta(minutes=15)
    # Short: SL above entry, TP below. A low this far down should hit TP.
    closed = update_open_trades(
        session, INSTRUMENT, bar_ts, bar_high=2000.5, bar_low=1995.0, bar_close=1996.0
    )
    assert len(closed) == 1
    assert closed[0].id == trade_id
    assert closed[0].outcome == "tp"


def test_risk_rejected_candidates_are_still_tracked_to_an_outcome(session):
    trade_id = _open(session, accepted=False)
    bar_ts = ENTRY_TS + timedelta(minutes=BAR_MINUTES)
    closed = update_open_trades(
        session, INSTRUMENT, bar_ts, bar_high=2000.5, bar_low=1998.5, bar_close=1999.0
    )
    assert len(closed) == 1
    assert closed[0].id == trade_id
    assert closed[0].signal_state == SignalState.REJECT


def test_update_over_bars_catches_up_an_sl_hit_several_bars_back(session):
    trade_id = _open(session)
    # Three M5 bars elapse (as if the engine missed two polls): the SL
    # is actually hit on the FIRST of them, not the last -- a
    # single-latest-bar check would miss it entirely.
    bars = pd.DataFrame(
        {
            "high": [2000.2, 2000.3, 2000.4],
            "low": [1998.5, 1990.0, 1990.0],  # SL hit on bar 1 already
            "close": [1999.0, 1995.0, 1996.0],
        },
        index=[ENTRY_TS + timedelta(minutes=5 * i) for i in (1, 2, 3)],
    )
    closed = update_open_trades_over_bars(session, INSTRUMENT, bars)
    assert len(closed) == 1
    assert closed[0].id == trade_id
    assert closed[0].outcome == "sl"
    assert closed[0].exit_ts == bars.index[0]


def test_update_over_bars_resolves_tp_only_once_min_hold_has_elapsed(session):
    trade_id = _open(session)
    bars = pd.DataFrame(
        {"high": [2005.0, 2005.0], "low": [1999.9, 1999.9], "close": [2001.0, 2004.0]},
        index=[ENTRY_TS + timedelta(minutes=5), ENTRY_TS + timedelta(minutes=15)],
    )
    closed = update_open_trades_over_bars(session, INSTRUMENT, bars)
    assert len(closed) == 1
    assert closed[0].id == trade_id
    assert closed[0].outcome == "tp"
    assert closed[0].exit_ts == bars.index[1]


def test_update_over_bars_stops_early_once_nothing_is_open(session):
    _open(session)
    bars = pd.DataFrame(
        {
            "high": [2000.2, 2000.3, 2000.4],
            "low": [1998.5, 1990.0, 1.0],  # the second bar already hits SL
            "close": [1999.0, 1995.0, 1996.0],
        },
        index=[ENTRY_TS + timedelta(minutes=5 * i) for i in (1, 2, 3)],
    )
    closed = update_open_trades_over_bars(session, INSTRUMENT, bars)
    assert len(closed) == 1  # the one trade closes once, not once per remaining bar


def test_open_candidate_exists_detects_an_already_opened_candidate(session):
    assert open_candidate_exists(session, INSTRUMENT, "trend_pullback", ENTRY_TS) is False
    _open(session)
    assert open_candidate_exists(session, INSTRUMENT, "trend_pullback", ENTRY_TS) is True


def test_open_candidate_exists_is_keyed_by_strategy_too(session):
    # Two different strategies firing on the exact same bar are two
    # distinct candidates, not a duplicate of one.
    _open(session)
    assert open_candidate_exists(session, INSTRUMENT, "trend_pullback", ENTRY_TS) is True
    assert open_candidate_exists(session, INSTRUMENT, "breakout_retest", ENTRY_TS) is False


def test_open_pending_candidate_is_excluded_from_update_open_trades(session):
    row = open_pending_candidate(
        session, _candidate(), instrument=INSTRUMENT,
        entry_zone_low=Decimal("1999.5"), entry_zone_high=Decimal("2000.5"),
    )
    assert row.status == "pending"
    assert row.signal_state == SignalState.CANDIDATE

    # A violent move that would otherwise stop the trade out immediately
    # must have no effect on a row that was never confirmed open.
    closed = update_open_trades(
        session, INSTRUMENT, ENTRY_TS + timedelta(minutes=5),
        bar_high=2000.0, bar_low=1.0, bar_close=1.0,
    )
    assert closed == []
    session.refresh(row)
    assert row.status == "pending"


def test_pending_candidates_query(session):
    open_pending_candidate(
        session, _candidate(), instrument=INSTRUMENT,
        entry_zone_low=Decimal("1999.5"), entry_zone_high=Decimal("2000.5"),
    )
    _open(session)  # an already-confirmed row, must not show up as pending

    pending = pending_candidates(session, INSTRUMENT)

    assert len(pending) == 1
    assert pending[0].signal_state == SignalState.CANDIDATE


def test_confirm_pending_candidate_sets_the_real_execution_price_and_opens_it(session):
    row = open_pending_candidate(
        session, _candidate(), instrument=INSTRUMENT,
        entry_zone_low=Decimal("1999.5"), entry_zone_high=Decimal("2000.5"),
    )

    confirm_pending_candidate(
        session, row,
        entry_price=Decimal("2001.23"), risk_limits=RiskLimits(), bar_minutes=BAR_MINUTES,
        tz_name="Asia/Jerusalem", no_overnight_cutoff=time(23, 30),
        signal_state=SignalState.BUY, rejection_reason=None, stop_distance=Decimal("6.0"),
        take_profit_r=Decimal("1.67"),
    )

    assert row.status == "open"
    assert row.signal_state == SignalState.BUY
    assert row.entry_price == Decimal("2001.23")
    assert row.stop_distance == Decimal("6.0")

    # Now resolvable like any other open trade.
    closed = update_open_trades(
        session, INSTRUMENT, ENTRY_TS + timedelta(minutes=5),
        bar_high=2001.23, bar_low=1990.0, bar_close=1995.0,
    )
    assert len(closed) == 1
    assert closed[0].outcome == "sl"
