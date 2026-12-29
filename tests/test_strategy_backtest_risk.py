import math
from datetime import UTC, datetime
from decimal import Decimal

import pandas as pd
import pytest

from pulse.broker_config import load_broker_config
from pulse.risk.limits import RiskLimits
from pulse.risk.sizing import size_position
from pulse.strategy.backtest import evaluate_candidates_with_risk, next_bar_execution_price
from pulse.strategy.costs import CostModel
from pulse.strategy.signals import CandidateSignal

BROKER_CONFIG = load_broker_config()
COST_MODEL = CostModel.from_broker_config(BROKER_CONFIG)

# Local midnight Asia/Jerusalem (winter, UTC+2) on 2024-01-02.
DAY1_LOCAL_MIDNIGHT_UTC = datetime(2024, 1, 1, 22, 0, tzinfo=UTC)
BAR_MINUTES = 5
ENTRY_PRICE = 2000.0

# The real, fixed stop/TP under the default RiskLimits at ENTRY_PRICE:
# stop = 0.30 x 1% margin x $2000 = $6.00; TP = 1.67 x stop = $10.02.
_DEFAULT_SIZE_DECISION = size_position(
    risk_limits=RiskLimits(), broker_config=BROKER_CONFIG,
    price_usd=Decimal(str(ENTRY_PRICE)), usd_to_ils=COST_MODEL.usd_to_ils,
)
STOP = float(_DEFAULT_SIZE_DECISION.stop_distance_usd)
TP = float(_DEFAULT_SIZE_DECISION.take_profit_distance_usd)


def _trigger(n_days: int = 2, price: float = ENTRY_PRICE) -> pd.DataFrame:
    idx = pd.date_range(
        DAY1_LOCAL_MIDNIGHT_UTC, periods=n_days * 288, freq=f"{BAR_MINUTES}min", tz=UTC
    )
    return pd.DataFrame({"open": price, "high": price, "low": price, "close": price}, index=idx)


def _regime(trigger: pd.DataFrame) -> pd.Series:
    return pd.Series(0.0, index=trigger.index)  # always "range"; not under test here


def _candidate(
    trigger: pd.DataFrame, bar_index: int, *, stop_distance: float = 1.0
) -> CandidateSignal:
    ts = trigger.index[bar_index]
    return CandidateSignal(
        ts=ts,
        strategy="trend_pullback",
        direction="long",
        entry_price=float(trigger["close"].iloc[bar_index]),
        stop_distance=stop_distance,
        reason="test",
    )


def test_a_second_candidate_while_a_position_is_open_is_rejected():
    trigger = _trigger()
    candidates = [_candidate(trigger, 50), _candidate(trigger, 55)]

    result = evaluate_candidates_with_risk(
        candidates,
        trigger,
        strategy="trend_pullback",
        cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG,
        risk_limits=RiskLimits(),
        regime_by_bar=_regime(trigger),
        max_bars=48,
    )

    assert len(result.trades) == 1
    assert result.trades[0].ts == trigger.index[50]
    assert len(result.rejections) == 1
    assert result.rejections[0].reason == "position_already_open"


def test_a_candidate_on_an_incomplete_bar_is_rejected_and_never_consumes_a_daily_slot():
    trigger = _trigger()
    incomplete_ts = trigger.index[20]
    candidates = [_candidate(trigger, 20), _candidate(trigger, 30)]
    incomplete_bars = pd.Series(False, index=trigger.index)
    incomplete_bars.loc[incomplete_ts] = True

    result = evaluate_candidates_with_risk(
        candidates,
        trigger,
        strategy="trend_pullback",
        cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG,
        risk_limits=RiskLimits(),
        regime_by_bar=_regime(trigger),
        max_bars=5,
        incomplete_bars=incomplete_bars,
    )

    assert len(result.trades) == 1
    assert result.trades[0].ts == trigger.index[30]
    assert len(result.rejections) == 1
    assert result.rejections[0].reason == "incomplete_bar"
    assert result.rejections[0].ts == incomplete_ts


def test_a_fourth_same_day_candidate_exceeds_the_daily_cap():
    trigger = _trigger()
    # Bar 20 (local 01:40) is safely past the 00:00-01:00 pause; spaced
    # well beyond max_bars so none overlaps the previous one.
    candidates = [_candidate(trigger, i) for i in (20, 30, 40, 50)]

    result = evaluate_candidates_with_risk(
        candidates,
        trigger,
        strategy="trend_pullback",
        cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG,
        risk_limits=RiskLimits(max_new_positions_per_day=3, max_stops_per_day=10),
        regime_by_bar=_regime(trigger),
        max_bars=5,
    )

    assert len(result.trades) == 3
    assert len(result.rejections) == 1
    assert result.rejections[0].reason == "max_positions_per_day"
    assert result.rejections[0].ts == trigger.index[50]


def test_pauses_for_the_day_after_max_stops_per_day():
    trigger = _trigger()
    risk_limits = RiskLimits(max_new_positions_per_day=10, max_stops_per_day=2)
    min_hold_bars = 3  # ceil(15min / 5min)
    entries = [20, 30, 40]  # bar 20 = local 01:40, past the 00:00-01:00 pause
    # Make every trade stop out shortly after the minimum hold ends.
    for entry in entries:
        breach_bar = entry + min_hold_bars + 1
        trigger.loc[trigger.index[breach_bar], "low"] = ENTRY_PRICE - STOP - 1

    candidates = [_candidate(trigger, i) for i in entries]

    result = evaluate_candidates_with_risk(
        candidates,
        trigger,
        strategy="trend_pullback",
        cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG,
        risk_limits=risk_limits,
        regime_by_bar=_regime(trigger),
        max_bars=5,
    )

    assert all(t.outcome == "sl" for t in result.trades)
    assert len(result.trades) == 2  # the 2 stops that trip the pause
    assert len(result.rejections) == 1
    assert result.rejections[0].reason == "daily_loss_paused"


def test_pauses_once_the_daily_nis_loss_threshold_is_reached():
    trigger = _trigger()
    # A high max_stops_per_day so the NIS threshold is what actually fires.
    risk_limits = RiskLimits(max_new_positions_per_day=50, max_stops_per_day=50)
    min_hold_bars = 3
    risk_per_stop_ils = _DEFAULT_SIZE_DECISION.risk_ils
    n_stops_needed = math.ceil(risk_limits.daily_loss_pause_ils / risk_per_stop_ils)
    entries = [20 + i * 10 for i in range(n_stops_needed + 1)]
    for entry in entries:
        breach_bar = entry + min_hold_bars + 1
        trigger.loc[trigger.index[breach_bar], "low"] = ENTRY_PRICE - STOP - 1

    candidates = [_candidate(trigger, i) for i in entries]

    result = evaluate_candidates_with_risk(
        candidates,
        trigger,
        strategy="trend_pullback",
        cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG,
        risk_limits=risk_limits,
        regime_by_bar=_regime(trigger),
        max_bars=5,
    )

    assert len(result.trades) == n_stops_needed
    assert len(result.rejections) == 1
    assert result.rejections[0].reason == "daily_loss_paused"


def test_capital_independent_uses_the_candidates_own_stop_distance():
    trigger = _trigger()
    candidates = [_candidate(trigger, 50, stop_distance=100.0)]  # far from the fixed-mise stop

    result = evaluate_candidates_with_risk(
        candidates,
        trigger,
        strategy="trend_pullback",
        cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG,
        risk_limits=RiskLimits(),
        regime_by_bar=_regime(trigger),
        capital_independent=True,
    )

    assert result.rejections == []
    assert len(result.trades) == 1


def test_capital_independent_never_pauses_on_stops_or_daily_loss():
    trigger = _trigger()
    risk_limits = RiskLimits(max_new_positions_per_day=10, max_stops_per_day=2)
    min_hold_bars = 3
    entries = [20, 30, 40, 50, 60]
    for entry in entries:
        breach_bar = entry + min_hold_bars + 1
        trigger.loc[trigger.index[breach_bar], "low"] = 1990.0
    candidates = [_candidate(trigger, i, stop_distance=1.0) for i in entries]

    result = evaluate_candidates_with_risk(
        candidates, trigger, strategy="trend_pullback", cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG, risk_limits=risk_limits,
        regime_by_bar=_regime(trigger), max_bars=5, capital_independent=True,
    )

    assert all(t.outcome == "sl" for t in result.trades)
    assert len(result.trades) == 5  # none rejected -- the pause never fires here
    assert not any(r.reason == "daily_loss_paused" for r in result.rejections)


def test_a_candidate_inside_the_daily_trading_pause_is_rejected():
    trigger = _trigger()
    candidates = [_candidate(trigger, 0)]  # bar 0 = local 00:00, inside the 00:00-01:00 pause

    result = evaluate_candidates_with_risk(
        candidates,
        trigger,
        strategy="trend_pullback",
        cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG,
        risk_limits=RiskLimits(),
        regime_by_bar=_regime(trigger),
    )

    assert result.trades == []
    assert result.rejections[0].reason == "outside_trading_hours"


def test_a_candidate_within_the_macro_blackout_window_is_rejected():
    trigger = _trigger()
    candidate = _candidate(trigger, 50)

    result = evaluate_candidates_with_risk(
        [candidate],
        trigger,
        strategy="trend_pullback",
        cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG,
        risk_limits=RiskLimits(),
        regime_by_bar=_regime(trigger),
        macro_events=[candidate.ts],
    )

    assert result.trades == []
    assert result.rejections[0].reason == "macro_blackout"


def test_next_bar_execution_price_uses_the_following_bars_open_plus_slippage():
    trigger = _trigger()
    trigger.loc[trigger.index[51], "open"] = 2010.0
    long_candidate = _candidate(trigger, 50)

    index, price = next_bar_execution_price(trigger, long_candidate, COST_MODEL)

    assert index == 51
    assert price == pytest.approx(2010.0 + float(COST_MODEL.slippage_usd))


def test_next_bar_execution_price_applies_slippage_against_a_short():
    trigger = _trigger()
    trigger.loc[trigger.index[51], "open"] = 2010.0
    short_candidate = CandidateSignal(
        ts=trigger.index[50], strategy="trend_pullback", direction="short",
        entry_price=2000.0, stop_distance=1.0, reason="test",
    )

    _, price = next_bar_execution_price(trigger, short_candidate, COST_MODEL)

    assert price == pytest.approx(2010.0 - float(COST_MODEL.slippage_usd))


def test_next_bar_execution_price_is_none_on_the_last_available_bar():
    trigger = _trigger()
    candidate = _candidate(trigger, len(trigger) - 1)

    assert next_bar_execution_price(trigger, candidate, COST_MODEL) is None


def test_a_candidate_on_the_last_bar_is_rejected_for_no_next_bar_to_execute_on():
    trigger = _trigger()
    candidates = [_candidate(trigger, len(trigger) - 1)]

    result = evaluate_candidates_with_risk(
        candidates, trigger, strategy="trend_pullback", cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG, risk_limits=RiskLimits(), regime_by_bar=_regime(trigger),
    )

    assert result.trades == []
    assert result.rejections[0].reason == "no_next_bar_for_execution"


def test_a_candidate_too_close_to_the_forced_exit_cutoff_is_rejected():
    trigger = _trigger()
    # Bar 281 = local 23:25, only 1 bar before the 23:30 no-overnight cutoff --
    # not enough room for the 15-minute (3-bar) minimum hold.
    candidates = [_candidate(trigger, 281)]

    result = evaluate_candidates_with_risk(
        candidates,
        trigger,
        strategy="trend_pullback",
        cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG,
        risk_limits=RiskLimits(),
        regime_by_bar=_regime(trigger),
    )

    assert result.trades == []
    assert result.rejections[0].reason == "insufficient_time_before_close"


def test_every_raw_candidate_ends_up_as_exactly_one_trade_or_one_rejection():
    trigger = _trigger()
    candidates = [_candidate(trigger, i) for i in (0, 10, 20, 30, 281)]

    result = evaluate_candidates_with_risk(
        candidates,
        trigger,
        strategy="trend_pullback",
        cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG,
        risk_limits=RiskLimits(),
        regime_by_bar=_regime(trigger),
        max_bars=5,
    )

    assert len(result.raw_signals) == len(result.trades) + len(result.rejections)


def test_evaluate_candidates_with_risk_is_deterministic():
    trigger = _trigger()
    candidates = [_candidate(trigger, i) for i in (10, 20, 30)]
    kwargs = dict(
        strategy="trend_pullback",
        cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG,
        risk_limits=RiskLimits(),
        regime_by_bar=_regime(trigger),
        max_bars=5,
    )

    first = evaluate_candidates_with_risk(candidates, trigger, **kwargs)
    second = evaluate_candidates_with_risk(candidates, trigger, **kwargs)

    assert first == second


@pytest.mark.parametrize("min_hold_minutes", [5, 15])
def test_stop_loss_exits_immediately_even_during_the_minimum_hold(min_hold_minutes):
    """The stop is live at the broker from the first bar -- the backtest
    must realize that loss immediately, not pretend the position was
    safely held through the minimum-hold window.

    Real entry is the candidate's signal bar + 1 (execution delay) --
    bar 51, not bar 50.
    """
    entry_index = 51
    trigger = _trigger()
    trigger.loc[trigger.index[entry_index + 1], "low"] = 1000.0  # a violent drop after entry
    candidates = [_candidate(trigger, 50)]

    result = evaluate_candidates_with_risk(
        candidates,
        trigger,
        strategy="trend_pullback",
        cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG,
        risk_limits=RiskLimits(min_hold_minutes=min_hold_minutes),
        regime_by_bar=_regime(trigger),
        max_bars=48,
    )

    assert len(result.trades) == 1
    assert result.trades[0].outcome == "sl"
    exit_index = trigger.index.get_loc(result.trades[0].exit_ts)
    assert exit_index - entry_index == 1  # never delayed by the minimum hold


@pytest.mark.parametrize("min_hold_minutes", [5, 15])
def test_take_profit_never_exits_before_the_configured_minimum_hold(min_hold_minutes):
    # Real entry is the candidate's signal bar + 1 (execution delay).
    entry_index = 51
    trigger = _trigger()
    # Touches TP (fixed-mise TP = entry + TP) one bar after entry, which
    # must not count -- only a later touch, once the minimum hold elapsed.
    trigger.loc[trigger.index[entry_index + 1], "high"] = ENTRY_PRICE + TP + 5
    min_hold_bars = -(-min_hold_minutes // BAR_MINUTES)
    trigger.loc[trigger.index[entry_index + min_hold_bars + 1], "high"] = ENTRY_PRICE + TP + 5
    candidates = [_candidate(trigger, 50)]

    result = evaluate_candidates_with_risk(
        candidates,
        trigger,
        strategy="trend_pullback",
        cost_model=COST_MODEL,
        broker_config=BROKER_CONFIG,
        risk_limits=RiskLimits(min_hold_minutes=min_hold_minutes),
        regime_by_bar=_regime(trigger),
        max_bars=48,
    )

    assert len(result.trades) == 1
    assert result.trades[0].outcome == "tp"
    exit_index = trigger.index.get_loc(result.trades[0].exit_ts)
    assert exit_index - entry_index >= min_hold_bars
    assert exit_index - entry_index > 1  # not the early, suppressed touch
