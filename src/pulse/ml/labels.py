"""Labels every ML candidate (`pulse.ml.candidates`) with its own
standalone triple-barrier outcome -- the fixed stop/TP rule
(`pulse.risk.sizing`), the shared execution-delay simulation
(`pulse.strategy.backtest.next_bar_execution_price`), and the broker costs
(`pulse.strategy.costs`). See the module docstring in `pulse.ml.candidates`
for why this does NOT apply the Risk Engine's sequential gates (one
position at a time, daily caps/ pauses, macro blackout, trading hours):
those become features, not exclusions, so the model can learn the
difference a real deployment would see.

The only candidates genuinely left unlabeled are ones with no
computable outcome at all: no next bar yet to execute on, an
incomplete source bar, or not enough bars left before the broker's own
forced overnight close to even satisfy the minimum hold -- structural
impossibilities, not risk-availability choices.
"""

import math
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

import pandas as pd

from pulse.broker_config import BrokerConfig
from pulse.risk.limits import RiskLimits
from pulse.risk.rules import next_forced_exit
from pulse.risk.sizing import size_position
from pulse.strategy.backtest import next_bar_execution_price
from pulse.strategy.costs import CostModel, apply_costs
from pulse.strategy.labeling import label_trailing_stop, label_triple_barrier
from pulse.strategy.signals import CandidateSignal, Direction

DEFAULT_MAX_BARS = 48
ExitVariant = Literal["fixed_tp", "trailing_stop"]


@dataclass(frozen=True)
class LabeledCandidate:
    candidate: CandidateSignal
    execution_ts: pd.Timestamp
    entry_price: float
    direction: Direction
    stop_distance: float
    take_profit_r: float
    outcome: str  # "tp" | "sl" | "time"
    exit_ts: pd.Timestamp
    r_multiple_gross: float
    r_multiple_net: float  # after broker costs (spread/slippage/tax)
    hit_tp: bool  # the meta-labeling target: reached TP before SL, after costs
    risk_ils: float  # what this candidate's own stop-loss would have cost, in ILS


def _bar_minutes(index: pd.DatetimeIndex) -> int:
    if len(index) < 2:
        raise ValueError("need at least two bars to infer the bar size")
    return int((index[1] - index[0]).total_seconds() // 60)


def label_candidates(
    candidates: list[CandidateSignal],
    trigger_mid: pd.DataFrame,
    *,
    broker_config: BrokerConfig,
    cost_model: CostModel,
    risk_limits: RiskLimits,
    observed_spread: pd.Series | None = None,
    incomplete_bars: pd.Series | None = None,
    max_bars: int = DEFAULT_MAX_BARS,
    exit_variant: ExitVariant = "fixed_tp",
    breakeven_trigger_r: float = 1.0,
) -> list[LabeledCandidate]:
    """`exit_variant="trailing_stop"` is the protocol's `STOP_SUIVEUR` (see
    `docs/f_protocol.md`, parameters fixed before any test): no fixed
    take-profit, so `hit_tp` -- the meta-labeling target -- is redefined
    for this variant as "closed with a positive R-multiple" (gross,
    before costs), the natural equivalent of "reached TP before SL"
    when there is no fixed TP to reach.
    """
    tz_name = broker_config.trading_hours.timezone
    bar_minutes = _bar_minutes(trigger_mid.index)
    min_hold_bars = math.ceil(risk_limits.min_hold_minutes / bar_minutes)

    labeled: list[LabeledCandidate] = []
    for candidate in candidates:
        if incomplete_bars is not None and bool(incomplete_bars.get(candidate.ts, False)):
            continue

        execution = next_bar_execution_price(trigger_mid, candidate, cost_model)
        if execution is None:
            continue
        entry_index, entry_price = execution

        size_decision = size_position(
            risk_limits=risk_limits, broker_config=broker_config,
            price_usd=Decimal(str(entry_price)), usd_to_ils=cost_model.usd_to_ils,
        )
        stop_distance = float(size_decision.stop_distance_usd)
        take_profit_r = float(risk_limits.take_profit_r)

        forced_exit_ts = next_forced_exit(
            candidate.ts, cutoff_local_time=risk_limits.no_overnight_cutoff_local_time,
            tz_name=tz_name,
        )
        bars_before_close = trigger_mid.index.searchsorted(forced_exit_ts, side="right") - 1
        max_bars_for_trade = min(max_bars, bars_before_close - entry_index)
        if max_bars_for_trade < min_hold_bars:
            continue

        if exit_variant == "trailing_stop":
            label = label_trailing_stop(
                trigger_mid["high"], trigger_mid["low"], trigger_mid["close"],
                entry_index=entry_index, entry_price=entry_price, direction=candidate.direction,
                stop_distance=stop_distance, max_bars=max_bars_for_trade,
                min_hold_bars=min_hold_bars, breakeven_trigger_r=breakeven_trigger_r,
            )
        else:
            label = label_triple_barrier(
                trigger_mid["high"], trigger_mid["low"], trigger_mid["close"],
                entry_index=entry_index, entry_price=entry_price, direction=candidate.direction,
                stop_distance=stop_distance, take_profit_r=take_profit_r,
                max_bars=max_bars_for_trade, min_hold_bars=min_hold_bars,
            )

        execution_ts = trigger_mid.index[entry_index]
        spread = None
        if observed_spread is not None and execution_ts in observed_spread.index:
            raw = observed_spread.loc[execution_ts]
            spread = Decimal(str(raw)) if pd.notna(raw) else None

        pnl = apply_costs(
            cost_model, r_multiple_gross=Decimal(str(label.r_multiple)),
            stop_distance_usd=Decimal(str(stop_distance)), position_size_oz=size_decision.size_oz,
            exit_was_stopped=label.outcome == "sl", observed_spread=spread,
        )

        labeled.append(
            LabeledCandidate(
                candidate=candidate, execution_ts=execution_ts, entry_price=entry_price,
                direction=candidate.direction, stop_distance=stop_distance,
                take_profit_r=take_profit_r, outcome=label.outcome, exit_ts=label.exit_ts,
                r_multiple_gross=label.r_multiple,
                r_multiple_net=float(pnl.net_r_after_costs),
                hit_tp=bool(label.r_multiple > 0) if exit_variant == "trailing_stop"
                else (label.outcome == "tp"),
                risk_ils=float(size_decision.risk_ils),
            )
        )
    return labeled
