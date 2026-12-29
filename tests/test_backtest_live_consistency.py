"""Cross-checks `pulse.strategy.backtest`'s sequential Risk Engine walk
against `pulse.live.engine`'s DB-derived risk gate: the backtest and the
live engine must give the same signal on the same bars.

The two are genuinely separate implementations -- the backtest tracks
`positions_today`/`open_until_ts` in local Python variables across one
in-order pass; the live engine re-derives the same facts from the
`trades` table on every call (`pulse.live.risk_state`), since it can be
killed and restarted at any point. Nothing before this test proved
those two code paths actually agree on the same inputs, only that each
is internally consistent on its own (`test_strategy_backtest_risk.py`,
`test_live_engine.py::TestRiskGate`).

Three gates are cross-checked: position already open, the daily position
cap and the macro blackout window -- not every gate
(min-hold-vs-forced-exit and minimum-size rejection are still only tested
on each side separately), but enough that the two implementations cannot
silently diverge on the gates most likely to actually fire in practice.

Candidate *generation* itself needs no such cross-check: both modules
call the exact same generator functions (same function objects, not
reimplementations), so they cannot diverge there by construction --
also asserted below.
"""

from datetime import UTC, datetime, timedelta

import pandas as pd

from pulse.broker_config import load_broker_config
from pulse.db.models import SignalState
from pulse.live import engine as live_engine
from pulse.live.paper import open_paper_trade, update_open_trades
from pulse.risk.limits import RiskLimits
from pulse.strategy import backtest
from pulse.strategy.costs import CostModel
from pulse.strategy.signals import CandidateSignal

BROKER_CONFIG = load_broker_config()
COST_MODEL = CostModel.from_broker_config(BROKER_CONFIG)
INSTRUMENT = "XAUUSD"
DAY1_LOCAL_MIDNIGHT_UTC = datetime(2024, 1, 1, 22, 0, tzinfo=UTC)
BAR_MINUTES = 5


def test_backtest_and_live_share_the_same_signal_generator_functions():
    """Not "produce equal output on one example" -- literally the same
    function objects for all 3 core strategies, so they can never
    silently diverge."""
    assert backtest._SIGNAL_GENERATORS == live_engine.CORE_STRATEGY_GENERATORS


def _trigger(n_days: int = 1, price: float = 2000.0) -> pd.DataFrame:
    idx = pd.date_range(
        DAY1_LOCAL_MIDNIGHT_UTC, periods=n_days * 288, freq=f"{BAR_MINUTES}min", tz=UTC
    )
    return pd.DataFrame({"open": price, "high": price, "low": price, "close": price}, index=idx)


def _candidate(
    trigger: pd.DataFrame, bar_index: int, *, stop_distance: float = 1.0
) -> CandidateSignal:
    ts = trigger.index[bar_index]
    return CandidateSignal(
        ts=ts, strategy="trend_pullback", direction="long",
        entry_price=float(trigger["close"].iloc[bar_index]), stop_distance=stop_distance,
        reason="test",
    )


def _run_both(
    session, trigger, candidates, risk_limits, *, macro_events=None
) -> tuple[list[str], list[str]]:
    """Runs the same candidates through the backtest's sequential walk
    and, separately, through the live gate one at a time (as they'd
    actually arrive), returning each side's ordered list of decisions
    ("accepted" or a rejection reason)."""
    bt_result = backtest.evaluate_candidates_with_risk(
        candidates, trigger, strategy="trend_pullback", cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG, risk_limits=risk_limits,
        regime_by_bar=pd.Series(0.0, index=trigger.index), max_bars=48,
        macro_events=macro_events,
    )
    bt_decision_by_ts = {t.ts: "accepted" for t in bt_result.trades}
    bt_decision_by_ts.update({r.ts: r.reason for r in bt_result.rejections})
    bt_order = [bt_decision_by_ts[c.ts] for c in candidates]

    config = live_engine.LiveInstrumentConfig(
        instrument=INSTRUMENT, yahoo_symbol="GC=F", broker_config=BROKER_CONFIG,
        cost_model=COST_MODEL, capital_independent=False,
        tz_name=BROKER_CONFIG.trading_hours.timezone,
    )

    live_order = []
    for candidate in candidates:
        # Catches any still-open trade up on the time that has passed
        # as of THIS candidate's own arrival -- exactly what a real
        # live poll does (process new bars up to now, then look at new
        # candidates). Flat price throughout, so this only ever closes
        # something via the time barrier, matching the backtest's own
        # flat-price assumption; it correctly leaves an earlier trade
        # open if this candidate arrives before that trade's own
        # max-hold deadline, same as the backtest's `open_until_ts`.
        price = float(candidate.entry_price)
        update_open_trades(
            session, INSTRUMENT, candidate.ts, bar_high=price, bar_low=price, bar_close=price
        )

        accepted, reason = live_engine._risk_gate(
            session, candidate, now=candidate.ts, config=config, risk_limits=risk_limits,
            macro_events=macro_events or [],
        )
        if accepted:
            signal_state = SignalState.BUY if candidate.direction == "long" else SignalState.SELL
        else:
            signal_state = SignalState.REJECT
        stop_distance, take_profit_r = live_engine._stop_and_take_profit(
            candidate, config, risk_limits
        )
        open_paper_trade(
            session, candidate, instrument=INSTRUMENT, risk_limits=risk_limits,
            bar_minutes=BAR_MINUTES, tz_name=config.tz_name,
            no_overnight_cutoff=risk_limits.no_overnight_cutoff_local_time,
            signal_state=signal_state, rejection_reason=reason,
            stop_distance=stop_distance, take_profit_r=take_profit_r,
        )
        live_order.append("accepted" if accepted else reason)

    return bt_order, live_order


def test_backtest_and_live_agree_on_position_already_open(session):
    trigger = _trigger()
    candidates = [_candidate(trigger, 50), _candidate(trigger, 55)]
    bt_order, live_order = _run_both(session, trigger, candidates, RiskLimits())
    assert live_order == bt_order
    assert bt_order == ["accepted", "position_already_open"]


def test_backtest_and_live_agree_on_the_daily_position_cap(session):
    # Spaced far enough apart (48 bars = default max_bars) that each
    # position resolves by time-out before the next arrives, so this
    # exercises the daily cap specifically, not "position already open".
    trigger = _trigger()
    candidates = [_candidate(trigger, i) for i in (50, 100, 150, 200)]
    risk_limits = RiskLimits()  # max_new_positions_per_day defaults to 3
    bt_order, live_order = _run_both(session, trigger, candidates, risk_limits)
    assert live_order == bt_order
    assert bt_order == ["accepted", "accepted", "accepted", "max_positions_per_day"]


def test_backtest_and_live_agree_on_the_macro_blackout(session):
    trigger = _trigger()
    candidate = _candidate(trigger, 50)
    macro_events = [candidate.ts]  # an event exactly at the candidate's own bar
    bt_order, live_order = _run_both(
        session, trigger, [candidate], RiskLimits(), macro_events=macro_events
    )
    assert live_order == bt_order
    assert bt_order == ["macro_blackout"]


def test_backtest_and_live_agree_just_outside_the_macro_blackout(session):
    trigger = _trigger()
    candidate = _candidate(trigger, 50)
    macro_events = [candidate.ts - timedelta(minutes=20)]  # clears the default 15min window
    bt_order, live_order = _run_both(
        session, trigger, [candidate], RiskLimits(), macro_events=macro_events
    )
    assert live_order == bt_order
    assert bt_order == ["accepted"]
