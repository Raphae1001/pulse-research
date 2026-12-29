from datetime import UTC, datetime
from decimal import Decimal

import pandas as pd

from pulse.broker_config import load_broker_config
from pulse.ml.labels import label_candidates
from pulse.risk.limits import RiskLimits
from pulse.risk.sizing import size_position
from pulse.strategy.costs import CostModel
from pulse.strategy.signals import CandidateSignal

BROKER_CONFIG = load_broker_config()
COST_MODEL = CostModel.from_broker_config(BROKER_CONFIG)
RISK_LIMITS = RiskLimits()

DAY1_LOCAL_MIDNIGHT_UTC = datetime(2024, 1, 1, 22, 0, tzinfo=UTC)
BAR_MINUTES = 5
ENTRY_PRICE = 2000.0

_SIZE_DECISION = size_position(
    risk_limits=RISK_LIMITS, broker_config=BROKER_CONFIG,
    price_usd=Decimal(str(ENTRY_PRICE)), usd_to_ils=COST_MODEL.usd_to_ils,
)
STOP = float(_SIZE_DECISION.stop_distance_usd)


def _trigger(n_days: int = 2, price: float = ENTRY_PRICE) -> pd.DataFrame:
    idx = pd.date_range(
        DAY1_LOCAL_MIDNIGHT_UTC, periods=n_days * 288, freq=f"{BAR_MINUTES}min", tz=UTC
    )
    return pd.DataFrame({"open": price, "high": price, "low": price, "close": price}, index=idx)


def _candidate(trigger: pd.DataFrame, bar_index: int, *, direction="long") -> CandidateSignal:
    ts = trigger.index[bar_index]
    return CandidateSignal(
        ts=ts, strategy="trend_pullback", direction=direction,
        entry_price=float(trigger["close"].iloc[bar_index]), stop_distance=1.0, reason="test",
    )


def _label(trigger, candidates, **kwargs):
    return label_candidates(
        candidates, trigger, broker_config=BROKER_CONFIG, cost_model=COST_MODEL,
        risk_limits=RISK_LIMITS, **kwargs,
    )


def test_overlapping_candidates_are_both_labeled_independently():
    """Unlike evaluate_candidates_with_risk, a second candidate while
    the first is "still open" is NOT dropped -- meta-labeling needs
    every candidate's own standalone outcome."""
    trigger = _trigger()
    candidates = [_candidate(trigger, 50), _candidate(trigger, 55)]
    labeled = _label(trigger, candidates)
    assert len(labeled) == 2


def test_a_long_that_reaches_take_profit_is_labeled_hit_tp():
    trigger = _trigger()
    tp_price = ENTRY_PRICE + float(RISK_LIMITS.take_profit_r) * STOP + 1
    # TP only becomes live after the minimum hold -- push it beyond that.
    trigger.loc[trigger.index[70], "high"] = tp_price
    labeled = _label(trigger, [_candidate(trigger, 50)])
    assert len(labeled) == 1
    assert labeled[0].outcome == "tp"
    assert labeled[0].hit_tp is True


def test_a_long_that_hits_stop_is_labeled_not_hit_tp():
    trigger = _trigger()
    # Entry executes at bar 51 (the signal's next bar); the triple
    # barrier starts checking the bar AFTER that, i.e. bar 52.
    trigger.loc[trigger.index[52], "low"] = ENTRY_PRICE - STOP - 1
    labeled = _label(trigger, [_candidate(trigger, 50)])
    assert len(labeled) == 1
    assert labeled[0].outcome == "sl"
    assert labeled[0].hit_tp is False
    assert labeled[0].r_multiple_gross == -1.0


def test_a_flat_price_run_times_out_with_a_small_net_r():
    trigger = _trigger()
    labeled = _label(trigger, [_candidate(trigger, 50)], max_bars=10)
    assert len(labeled) == 1
    assert labeled[0].outcome == "time"
    assert labeled[0].hit_tp is False


def test_execution_is_the_next_bars_open_plus_slippage_not_the_signal_bars_close():
    trigger = _trigger()
    signal_index = 50
    trigger.loc[trigger.index[signal_index], "close"] = 1990.0  # signal bar's own close
    trigger.loc[trigger.index[signal_index + 1], "open"] = 2010.0  # next bar's open
    candidate = CandidateSignal(
        ts=trigger.index[signal_index], strategy="trend_pullback", direction="long",
        entry_price=1990.0, stop_distance=1.0, reason="test",
    )
    labeled = _label(trigger, [candidate])
    assert len(labeled) == 1
    assert labeled[0].entry_price == 2010.0 + float(COST_MODEL.slippage_usd)
    assert labeled[0].execution_ts == trigger.index[signal_index + 1]


def test_no_next_bar_is_left_unlabeled():
    trigger = _trigger()
    last_index = len(trigger) - 1
    candidate = _candidate(trigger, last_index)
    labeled = _label(trigger, [candidate])
    assert labeled == []


def test_an_incomplete_source_bar_is_left_unlabeled():
    trigger = _trigger()
    candidate = _candidate(trigger, 50)
    incomplete = pd.Series(False, index=trigger.index)
    incomplete.loc[candidate.ts] = True
    labeled = _label(trigger, [candidate], incomplete_bars=incomplete)
    assert labeled == []


def test_insufficient_time_before_the_forced_close_is_left_unlabeled():
    trigger = _trigger()
    # Local midnight Asia/Jerusalem (winter, UTC+2) on day 2 is UTC
    # 22:00; the no-overnight cutoff defaults to 23:30 local, i.e. UTC
    # 21:30 -- a candidate 5 minutes before that has no room left for
    # the 15-minute minimum hold.
    near_cutoff_ts = datetime(2024, 1, 2, 21, 25, tzinfo=UTC)
    idx = trigger.index.get_loc(near_cutoff_ts)
    candidate = _candidate(trigger, idx)
    labeled = _label(trigger, [candidate])
    assert labeled == []


def test_net_r_reflects_real_costs_lower_than_gross_for_a_winner():
    trigger = _trigger()
    trigger.loc[trigger.index[70], "high"] = (
        ENTRY_PRICE + float(RISK_LIMITS.take_profit_r) * STOP + 1
    )
    labeled = _label(trigger, [_candidate(trigger, 50)])
    assert len(labeled) == 1
    assert labeled[0].r_multiple_net < labeled[0].r_multiple_gross


def test_trailing_stop_variant_never_reports_a_tp_outcome_but_can_hit_tp():
    """STOP_SUIVEUR (docs/f_protocol.md): no fixed TP exists, so `outcome` is
    always "sl" or "time" -- but a comfortably favorable move with no
    retracement should still count as `hit_tp=True` (the meta-labeling
    target redefined for this variant as "closed with a positive
    gross R-multiple")."""
    trigger = _trigger()
    trigger.loc[trigger.index[71:], "close"] = ENTRY_PRICE + 3 * STOP
    trigger.loc[trigger.index[71:], "high"] = ENTRY_PRICE + 3 * STOP + 0.5
    trigger.loc[trigger.index[71:], "low"] = ENTRY_PRICE + 3 * STOP - 0.5
    labeled = _label(trigger, [_candidate(trigger, 50)], exit_variant="trailing_stop")

    assert len(labeled) == 1
    assert labeled[0].outcome != "tp"
    assert labeled[0].hit_tp
    assert labeled[0].r_multiple_gross > 0


def test_trailing_stop_variant_breakeven_exit_is_not_hit_tp():
    trigger = _trigger()
    # Runs to +1R then retraces exactly to breakeven.
    trigger.loc[trigger.index[71], "high"] = ENTRY_PRICE + STOP + 1
    trigger.loc[trigger.index[72:], "close"] = ENTRY_PRICE
    trigger.loc[trigger.index[72:], "high"] = ENTRY_PRICE + 0.5
    trigger.loc[trigger.index[72:], "low"] = ENTRY_PRICE - 0.5
    labeled = _label(trigger, [_candidate(trigger, 50)], exit_variant="trailing_stop")

    assert len(labeled) == 1
    assert labeled[0].outcome == "sl"
    assert not labeled[0].hit_tp
    assert labeled[0].r_multiple_gross == 0.0
