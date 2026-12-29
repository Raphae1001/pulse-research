"""Purged walk-forward backtest: runs a strategy over a date range,
labels each candidate with the triple barrier, prices it with the cost
model, and reports the metrics a strategy is judged on.

Determinism (two identical runs give identical results): nothing here
uses unseeded randomness. The only randomness
-- the bootstrap confidence interval -- takes an explicit `rng_seed` and
always uses it through `numpy.random.default_rng`, never the global
numpy RNG state.
"""

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from pulse.broker_config import BrokerConfig
from pulse.risk.limits import RiskLimits
from pulse.risk.rules import is_within_macro_blackout, is_within_trading_pause, next_forced_exit
from pulse.risk.sizing import size_position
from pulse.strategy import signals
from pulse.strategy.costs import CostModel, Direction, PnlBreakdown, apply_costs
from pulse.strategy.indicators import adx as adx_indicator
from pulse.strategy.labeling import label_triple_barrier

Regime = Literal["trend", "range"]

_SIGNAL_GENERATORS = {
    "trend_pullback": signals.generate_trend_pullback_signals,
    "breakout_retest": signals.generate_breakout_retest_signals,
    "volatility_expansion": signals.generate_volatility_expansion_signals,
}


@dataclass(frozen=True)
class Trade:
    ts: pd.Timestamp
    exit_ts: pd.Timestamp
    strategy: str
    direction: Direction
    outcome: str  # "tp" | "sl" | "time"
    regime: Regime
    r_multiple_gross: float
    pnl: PnlBreakdown


def next_bar_execution_price(
    trigger_mid: pd.DataFrame, candidate: signals.CandidateSignal, cost_model: CostModel
) -> tuple[int, float] | None:
    """Simulates the 30s-1min delay of a manual execution -- M5/M15 bars
    are the finest resolution available, so the real entry is
    modeled as the NEXT bar's open price (not the signal bar's own
    close), plus `cost_model.slippage_usd` in the unfavorable
    direction. Used identically by the backtest and the live engine
    (imported there, not reimplemented) so the two can never silently
    diverge on this.

    Returns `(next_bar_index, entry_price)`, or `None` if there is no
    next bar yet -- the signal fired on the newest bar currently
    available. The backtest rejects such a candidate outright (there
    is no "later" in a fixed historical range); the live engine simply
    waits for the next bar to exist before executing it.
    """
    entry_index = trigger_mid.index.get_loc(candidate.ts)
    next_index = entry_index + 1
    if next_index >= len(trigger_mid):
        return None
    next_open = float(trigger_mid["open"].iloc[next_index])
    slippage = float(cost_model.slippage_usd)
    entry_price = next_open + slippage if candidate.direction == "long" else next_open - slippage
    return next_index, entry_price


def _regime_at(adx_series: pd.Series, ts: pd.Timestamp, threshold: float) -> Regime:
    value = adx_series.get(ts)
    if value is None or pd.isna(value):
        return "range"
    return "trend" if value >= threshold else "range"


def run_strategy(
    trigger_mid: pd.DataFrame,
    filter_mid: pd.DataFrame,
    *,
    strategy: str,
    cost_model: CostModel,
    take_profit_r: float = 2.0,
    max_bars: int = 48,
    regime_adx_threshold: float = 20.0,
    observed_spread: pd.Series | None = None,
    strategy_params: dict | None = None,
) -> list[Trade]:
    """Generate candidates for `strategy`, label each with the triple
    barrier, price each with `cost_model`, and return the resulting
    trades in chronological order.

    `trigger_mid`/`filter_mid` are the costs-free "mid" OHLC frames (see
    `signals.mid_ohlc`); `observed_spread`, if given, is looked up by
    entry timestamp to use the real observed spread instead of the cost
    model's default for that trade.
    """
    if strategy not in _SIGNAL_GENERATORS:
        raise ValueError(f"unknown strategy {strategy!r}; choose from {sorted(_SIGNAL_GENERATORS)}")

    generator = _SIGNAL_GENERATORS[strategy]
    candidates = generator(trigger_mid, filter_mid, **(strategy_params or {}))

    regime_adx = adx_indicator(filter_mid["high"], filter_mid["low"], filter_mid["close"])["adx"]
    regime_by_bar = signals.as_of_last_closed(regime_adx, trigger_mid.index)

    trades: list[Trade] = []
    for candidate in candidates:
        entry_index = trigger_mid.index.get_loc(candidate.ts)
        label = label_triple_barrier(
            trigger_mid["high"],
            trigger_mid["low"],
            trigger_mid["close"],
            entry_index=entry_index,
            entry_price=candidate.entry_price,
            direction=candidate.direction,
            stop_distance=candidate.stop_distance,
            take_profit_r=take_profit_r,
            max_bars=max_bars,
        )

        spread = None
        if observed_spread is not None and candidate.ts in observed_spread.index:
            raw = observed_spread.loc[candidate.ts]
            spread = Decimal(str(raw)) if pd.notna(raw) else None

        pnl = apply_costs(
            cost_model,
            r_multiple_gross=Decimal(str(label.r_multiple)),
            stop_distance_usd=Decimal(str(candidate.stop_distance)),
            position_size_oz=Decimal("1"),
            exit_was_stopped=label.outcome == "sl",
            observed_spread=spread,
        )

        trades.append(
            Trade(
                ts=candidate.ts,
                exit_ts=label.exit_ts,
                strategy=strategy,
                direction=candidate.direction,
                outcome=label.outcome,
                regime=_regime_at(regime_by_bar, candidate.ts, regime_adx_threshold),
                r_multiple_gross=label.r_multiple,
                pnl=pnl,
            )
        )

    return sorted(trades, key=lambda t: t.ts)


@dataclass(frozen=True)
class Rejection:
    ts: pd.Timestamp
    strategy: str
    direction: Direction
    reason: str


@dataclass(frozen=True)
class RiskAwareBacktestResult:
    """What the backtest reports separately: every raw candidate the
    strategy generated, every one rejected (and why), and only the ones
    that actually became trades.
    """

    raw_signals: list[signals.CandidateSignal]
    rejections: list[Rejection]
    trades: list[Trade]

    @property
    def rejection_counts_by_reason(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for rejection in self.rejections:
            counts[rejection.reason] = counts.get(rejection.reason, 0) + 1
        return counts


def _bar_minutes(index: pd.DatetimeIndex) -> int:
    if len(index) < 2:
        raise ValueError("need at least two bars to infer the bar size")
    return int((index[1] - index[0]).total_seconds() // 60)


def evaluate_candidates_with_risk(
    candidates: list[signals.CandidateSignal],
    trigger_mid: pd.DataFrame,
    *,
    strategy: str,
    cost_model: CostModel,
    broker_config: BrokerConfig,
    risk_limits: RiskLimits,
    regime_by_bar: pd.Series,
    take_profit_r_fallback: float = 2.0,
    max_bars: int = 48,
    regime_adx_threshold: float = 20.0,
    observed_spread: pd.Series | None = None,
    macro_events: list[datetime] | None = None,
    incomplete_bars: pd.Series | None = None,
    capital_independent: bool = False,
) -> RiskAwareBacktestResult:
    """The constraint-enforcing core behind `run_strategy_with_risk`,
    taking an already-generated candidate list directly -- the layer
    worth unit-testing precisely, and the one the live engine calls
    with candidates generated one at a time instead of a whole backtest
    range at once.

    Under the same constraints real trading would face: one position at
    a time, 0-3 new positions/day, a minimum hold, no overnight (forced
    exit before the broker's daily close), no entry within the macro
    blackout window, a stop for the day after `risk_limits.
    max_stops_per_day` full stop-losses OR `risk_limits.
    daily_loss_pause_ils` NIS of net loss (whichever comes first), and
    a stop/take-profit/size that are a fixed function of the price and
    the broker's real contract spec (`pulse.risk.sizing`), never of how
    much capital is available -- sizing can no longer reject a signal.

    Candidates are walked in chronological order with running
    day-by-day state (reset at local midnight in
    `broker_config.trading_hours.timezone`), so results depend on that
    order the same way real sequential trading would.

    `incomplete_bars`, if given (see `pulse.marketdata.completeness`), is
    a boolean series indexed like `trigger_mid`: True marks a bucket that
    is missing too many of its underlying M1 minutes to trust. A
    candidate on such a bar is rejected ("incomplete_bar") before any
    other check, so it never consumes a daily slot or counts toward the
    day's loss pause -- it is as if the strategy had never fired.

    `capital_independent`, if True, means there is no real broker
    contract/margin spec for this instrument yet (NSXUSD/WTIUSD as of
    2026-11-12): the mise-based stop/TP formula can't be computed, so
    the candidate's own reported `stop_distance` is used as-is (with
    `take_profit_r_fallback`, the old pre-mise-rule default) and sizing
    is nominal (1 unit) -- for isolating a strategy's raw R-multiple
    edge, not a real risk computation. Every other constraint still
    applies.
    """
    tz_name = broker_config.trading_hours.timezone
    bar_minutes = _bar_minutes(trigger_mid.index)
    min_hold_bars = math.ceil(risk_limits.min_hold_minutes / bar_minutes)
    candidates = sorted(candidates, key=lambda s: s.ts)

    rejections: list[Rejection] = []
    trades: list[Trade] = []

    current_local_day = None
    positions_today = 0
    stops_today = 0
    daily_loss_ils = Decimal("0")
    paused_for_today = False
    open_until_ts: pd.Timestamp | None = None

    def reject(candidate: signals.CandidateSignal, reason: str) -> None:
        rejections.append(
            Rejection(
                ts=candidate.ts, strategy=strategy, direction=candidate.direction, reason=reason
            )
        )

    for candidate in candidates:
        if incomplete_bars is not None and bool(incomplete_bars.get(candidate.ts, False)):
            reject(candidate, "incomplete_bar")
            continue
        local_day = candidate.ts.astimezone(ZoneInfo(tz_name)).date()
        if local_day != current_local_day:
            current_local_day = local_day
            positions_today = 0
            stops_today = 0
            daily_loss_ils = Decimal("0")
            paused_for_today = False

        if paused_for_today:
            reject(candidate, "daily_loss_paused")
            continue
        if open_until_ts is not None and candidate.ts < open_until_ts:
            reject(candidate, "position_already_open")
            continue
        if macro_events and is_within_macro_blackout(
            candidate.ts, macro_events, risk_limits.macro_blackout_minutes
        ):
            reject(candidate, "macro_blackout")
            continue
        if is_within_trading_pause(candidate.ts, broker_config.trading_hours):
            reject(candidate, "outside_trading_hours")
            continue
        if positions_today >= risk_limits.max_new_positions_per_day:
            reject(candidate, "max_positions_per_day")
            continue

        # The real entry is never the signal bar's own close -- it's
        # whatever the market does during the 30s-1min it takes to
        # act on the alert, approximated at M5/M15 resolution by the
        # NEXT bar's open + slippage.
        execution = next_bar_execution_price(trigger_mid, candidate, cost_model)
        if execution is None:
            reject(candidate, "no_next_bar_for_execution")
            continue
        entry_index, entry_price = execution

        if capital_independent:
            stop_distance = float(candidate.stop_distance)
            take_profit_r = take_profit_r_fallback
            position_size_oz = Decimal("1")
            risk_ils = Decimal("0")
        else:
            size_decision = size_position(
                risk_limits=risk_limits, broker_config=broker_config,
                price_usd=Decimal(str(entry_price)), usd_to_ils=cost_model.usd_to_ils,
            )
            stop_distance = float(size_decision.stop_distance_usd)
            take_profit_r = float(risk_limits.take_profit_r)
            position_size_oz = size_decision.size_oz
            risk_ils = size_decision.risk_ils

        forced_exit_ts = next_forced_exit(
            candidate.ts,
            cutoff_local_time=risk_limits.no_overnight_cutoff_local_time,
            tz_name=tz_name,
        )
        bars_before_close = trigger_mid.index.searchsorted(forced_exit_ts, side="right") - 1
        max_bars_for_trade = min(max_bars, bars_before_close - entry_index)

        if max_bars_for_trade < min_hold_bars:
            reject(candidate, "insufficient_time_before_close")
            continue

        label = label_triple_barrier(
            trigger_mid["high"],
            trigger_mid["low"],
            trigger_mid["close"],
            entry_index=entry_index,
            entry_price=entry_price,
            direction=candidate.direction,
            stop_distance=stop_distance,
            take_profit_r=take_profit_r,
            max_bars=max_bars_for_trade,
            min_hold_bars=min_hold_bars,
        )

        execution_ts = trigger_mid.index[entry_index]
        spread = None
        if observed_spread is not None and execution_ts in observed_spread.index:
            raw = observed_spread.loc[execution_ts]
            spread = Decimal(str(raw)) if pd.notna(raw) else None

        pnl = apply_costs(
            cost_model,
            r_multiple_gross=Decimal(str(label.r_multiple)),
            stop_distance_usd=Decimal(str(stop_distance)),
            position_size_oz=position_size_oz,
            exit_was_stopped=label.outcome == "sl",
            observed_spread=spread,
        )

        trades.append(
            Trade(
                ts=candidate.ts,
                exit_ts=label.exit_ts,
                strategy=strategy,
                direction=candidate.direction,
                outcome=label.outcome,
                regime=_regime_at(regime_by_bar, candidate.ts, regime_adx_threshold),
                r_multiple_gross=label.r_multiple,
                pnl=pnl,
            )
        )

        positions_today += 1
        open_until_ts = label.exit_ts
        if label.outcome == "sl":
            stops_today += 1
        daily_loss_ils += Decimal(str(label.r_multiple)) * risk_ils
        # capital_independent: no real sizing, so neither the stop count
        # nor a NIS loss figure means anything real -- same reasoning as
        # skipping the old capital-relative daily loss lock.
        if not capital_independent and (
            stops_today >= risk_limits.max_stops_per_day
            or -daily_loss_ils >= risk_limits.daily_loss_pause_ils
        ):
            paused_for_today = True

    return RiskAwareBacktestResult(raw_signals=candidates, rejections=rejections, trades=trades)


def run_strategy_with_risk(
    trigger_mid: pd.DataFrame,
    filter_mid: pd.DataFrame,
    *,
    strategy: str,
    cost_model: CostModel,
    broker_config: BrokerConfig,
    risk_limits: RiskLimits,
    take_profit_r_fallback: float = 2.0,
    max_bars: int = 48,
    regime_adx_threshold: float = 20.0,
    observed_spread: pd.Series | None = None,
    strategy_params: dict | None = None,
    macro_events: list[datetime] | None = None,
    incomplete_bars: pd.Series | None = None,
    capital_independent: bool = False,
) -> RiskAwareBacktestResult:
    """Generate `strategy`'s candidates over `trigger_mid`/`filter_mid`
    and run them through `evaluate_candidates_with_risk`. See that
    function for what the constraints are; this is just the convenience
    entry point that also builds the regime series.
    """
    if strategy not in _SIGNAL_GENERATORS:
        raise ValueError(f"unknown strategy {strategy!r}; choose from {sorted(_SIGNAL_GENERATORS)}")

    generator = _SIGNAL_GENERATORS[strategy]
    candidates = generator(trigger_mid, filter_mid, **(strategy_params or {}))

    regime_adx = adx_indicator(filter_mid["high"], filter_mid["low"], filter_mid["close"])["adx"]
    regime_by_bar = signals.as_of_last_closed(regime_adx, trigger_mid.index)

    return evaluate_candidates_with_risk(
        candidates,
        trigger_mid,
        strategy=strategy,
        cost_model=cost_model,
        broker_config=broker_config,
        risk_limits=risk_limits,
        regime_by_bar=regime_by_bar,
        take_profit_r_fallback=take_profit_r_fallback,
        max_bars=max_bars,
        regime_adx_threshold=regime_adx_threshold,
        observed_spread=observed_spread,
        macro_events=macro_events,
        incomplete_bars=incomplete_bars,
        capital_independent=capital_independent,
    )


@dataclass(frozen=True)
class WalkForwardSplit:
    train: tuple[date, date]
    validation: tuple[date, date]
    test: tuple[date, date]


def purged_walk_forward_splits(
    start: date,
    end: date,
    *,
    train_days: int,
    validation_days: int,
    test_days: int,
    embargo_days: int,
) -> list[WalkForwardSplit]:
    """Tile `[start, end]` into sequential, non-overlapping
    train -> embargo -> validation -> embargo -> test folds.

    `embargo_days` must be at least the longest trade's maximum duration
    (`max_bars` converted to calendar days): a trade whose label is still
    open when a fold boundary is crossed must not leak across it.
    """
    if embargo_days < 1:
        raise ValueError("embargo_days must be >= 1 (and >= the longest trade's max duration)")

    splits: list[WalkForwardSplit] = []
    cursor = start
    one_day = timedelta(days=1)

    while True:
        train_start = cursor
        train_end = train_start + timedelta(days=train_days - 1)
        validation_start = train_end + one_day + timedelta(days=embargo_days)
        validation_end = validation_start + timedelta(days=validation_days - 1)
        test_start = validation_end + one_day + timedelta(days=embargo_days)
        test_end = test_start + timedelta(days=test_days - 1)

        if test_end > end:
            break

        splits.append(
            WalkForwardSplit(
                train=(train_start, train_end),
                validation=(validation_start, validation_end),
                test=(test_start, test_end),
            )
        )
        cursor = test_end + one_day

    return splits


def _merge_independent_episodes(trades: list[Trade]) -> int:
    """Overlapping trade windows (ts..exit_ts) count as one episode -- the
    number of independent episodes, distinct from the raw trade count when
    strategies fire concurrently.
    """
    if not trades:
        return 0
    intervals = sorted((t.ts, t.exit_ts) for t in trades)
    episodes = 1
    current_end = intervals[0][1]
    for start, end in intervals[1:]:
        if start > current_end:
            episodes += 1
            current_end = end
        else:
            current_end = max(current_end, end)
    return episodes


@dataclass(frozen=True)
class GroupMetrics:
    trade_count: int
    expectancy_r_net: float
    expectancy_usd_net: float


@dataclass(frozen=True)
class BacktestMetrics:
    trade_count: int
    independent_episode_count: int
    expectancy_r_gross: float
    expectancy_r_net_before_tax: float
    expectancy_r_net_after_tax: float
    expectancy_ils_net_after_tax: float
    bootstrap_ci_95_r_net_after_tax: tuple[float, float]
    profit_factor_net_after_tax: float | None
    max_drawdown_r_net_after_tax: float
    # Brokers may forbid scalping (very short trades). Since the stop-loss
    # is live from bar 1 (see labeling.py), a real position can close by SL
    # in under 2 minutes even though PULSE never *chose* to close it --
    # this surfaces how often that happens.
    sl_trade_count: int = 0
    sl_within_2min_count: int = 0
    sl_within_2min_pct: float = 0.0
    sl_within_5min_count: int = 0
    sl_within_5min_pct: float = 0.0
    # Mean of each trade's spread cost expressed in R, i.e. how much of a
    # trade's 1R the spread alone eats regardless of its outcome.
    mean_spread_cost_r: float = 0.0
    # Win rate: fraction of trades net profitable after costs/tax -- not
    # the same as an SL/TP hit count, since a time-barrier exit can land on
    # either side of breakeven.
    win_rate_net_after_tax: float = 0.0
    # Monte Carlo probability of losing `loss_threshold_ils` over 300
    # trades: bootstrap-resamples this sample's own per-trade net ILS P&L
    # (independent draws, matching `bootstrap_ci`'s own method -- not a
    # claim that real trades are iid, just the same simplifying
    # assumption already used project-wide) into `monte_carlo_trades`-
    # long sequences and reports the fraction of sequences whose
    # cumulative P&L drops to `-loss_threshold_ils` or below at ANY
    # point along the path, not just at the end (a running-balance
    # breach, closer to what the daily-pause rule actually guards
    # against than a final-balance check would be).
    monte_carlo_ruin_probability: float = 0.0
    by_year: dict[int, GroupMetrics] = field(default_factory=dict)
    by_regime: dict[str, GroupMetrics] = field(default_factory=dict)


def bootstrap_ci(
    values: list[float], rng_seed: int, resamples: int = 2000, confidence: float = 0.95
) -> tuple[float, float]:
    if not values:
        return (float("nan"), float("nan"))
    rng = np.random.default_rng(rng_seed)
    arr = np.asarray(values)
    means = rng.choice(arr, size=(resamples, len(arr)), replace=True).mean(axis=1)
    half_tail_pct = (1 - confidence) / 2 * 100
    lo, hi = np.percentile(means, [half_tail_pct, 100 - half_tail_pct])
    return (float(lo), float(hi))


def monte_carlo_ruin_probability(
    net_ils_values: list[float],
    *,
    rng_seed: int,
    n_trades: int = 300,
    loss_threshold_ils: float = 200.0,
    simulations: int = 2000,
) -> float:
    """Resamples `net_ils_values` with replacement into `simulations`
    independent sequences of `n_trades` trades each, and returns the
    fraction of those sequences whose running cumulative P&L reaches
    `-loss_threshold_ils` or below at some point. Deterministic given
    the same inputs and `rng_seed`, same discipline as `bootstrap_ci`.
    """
    if not net_ils_values:
        return float("nan")
    rng = np.random.default_rng(rng_seed)
    arr = np.asarray(net_ils_values)
    draws = rng.choice(arr, size=(simulations, n_trades), replace=True)
    cumulative = np.cumsum(draws, axis=1)
    breached = (cumulative <= -loss_threshold_ils).any(axis=1)
    return float(breached.mean())


def _group_metrics(trades: list[Trade]) -> GroupMetrics:
    if not trades:
        return GroupMetrics(trade_count=0, expectancy_r_net=0.0, expectancy_usd_net=0.0)
    r_values = [float(t.pnl.net_r_after_costs) for t in trades]
    usd_values = [float(t.pnl.net_after_tax_usd) for t in trades]
    return GroupMetrics(
        trade_count=len(trades),
        expectancy_r_net=sum(r_values) / len(r_values),
        expectancy_usd_net=sum(usd_values) / len(usd_values),
    )


def compute_metrics(
    trades: list[Trade],
    *,
    rng_seed: int,
    bootstrap_resamples: int = 2000,
    monte_carlo_trades: int = 300,
    monte_carlo_loss_threshold_ils: float = 200.0,
    monte_carlo_simulations: int = 2000,
) -> BacktestMetrics:
    """Everything here is deterministic given the same `trades` and
    `rng_seed`: no step reads the global random state.
    """
    if not trades:
        return BacktestMetrics(
            trade_count=0,
            independent_episode_count=0,
            expectancy_r_gross=0.0,
            expectancy_r_net_before_tax=0.0,
            expectancy_r_net_after_tax=0.0,
            expectancy_ils_net_after_tax=0.0,
            bootstrap_ci_95_r_net_after_tax=(float("nan"), float("nan")),
            profit_factor_net_after_tax=None,
            max_drawdown_r_net_after_tax=0.0,
            win_rate_net_after_tax=0.0,
            monte_carlo_ruin_probability=float("nan"),
        )

    n = len(trades)
    gross_r = [t.r_multiple_gross for t in trades]
    net_before_tax_r = [float(t.pnl.net_before_tax_usd / t.pnl.one_r_usd) for t in trades]
    net_after_tax_r = [float(t.pnl.net_r_after_costs) for t in trades]
    net_after_tax_usd = [float(t.pnl.net_after_tax_usd) for t in trades]
    net_after_tax_ils = [float(t.pnl.net_after_tax_ils) for t in trades]

    gains = sum(v for v in net_after_tax_usd if v > 0)
    losses = -sum(v for v in net_after_tax_usd if v < 0)
    profit_factor = (gains / losses) if losses > 0 else None

    cumulative = np.cumsum(net_after_tax_r)
    running_max = np.maximum.accumulate(cumulative)
    drawdown = running_max - cumulative
    max_drawdown = float(drawdown.max()) if n else 0.0

    sl_trades = [t for t in trades if t.outcome == "sl"]
    sl_minutes = [(t.exit_ts - t.ts).total_seconds() / 60.0 for t in sl_trades]
    sl_trade_count = len(sl_trades)
    sl_within_2min_count = sum(1 for m in sl_minutes if m <= 2.0)
    sl_within_5min_count = sum(1 for m in sl_minutes if m <= 5.0)

    mean_spread_cost_r = sum(float(t.pnl.spread_cost_r) for t in trades) / n
    win_rate_net_after_tax = sum(1 for v in net_after_tax_r if v > 0) / n
    monte_carlo_ruin = monte_carlo_ruin_probability(
        net_after_tax_ils,
        rng_seed=rng_seed,
        n_trades=monte_carlo_trades,
        loss_threshold_ils=monte_carlo_loss_threshold_ils,
        simulations=monte_carlo_simulations,
    )

    by_year: dict[int, GroupMetrics] = {}
    for year in sorted({t.ts.year for t in trades}):
        by_year[year] = _group_metrics([t for t in trades if t.ts.year == year])

    by_regime: dict[str, GroupMetrics] = {}
    for regime in sorted({t.regime for t in trades}):
        by_regime[regime] = _group_metrics([t for t in trades if t.regime == regime])

    return BacktestMetrics(
        trade_count=n,
        independent_episode_count=_merge_independent_episodes(trades),
        expectancy_r_gross=sum(gross_r) / n,
        expectancy_r_net_before_tax=sum(net_before_tax_r) / n,
        expectancy_r_net_after_tax=sum(net_after_tax_r) / n,
        expectancy_ils_net_after_tax=sum(net_after_tax_ils) / n,
        bootstrap_ci_95_r_net_after_tax=bootstrap_ci(
            net_after_tax_r, rng_seed, bootstrap_resamples
        ),
        profit_factor_net_after_tax=profit_factor,
        max_drawdown_r_net_after_tax=max_drawdown,
        sl_trade_count=sl_trade_count,
        sl_within_2min_count=sl_within_2min_count,
        sl_within_2min_pct=sl_within_2min_count / sl_trade_count if sl_trade_count else 0.0,
        sl_within_5min_count=sl_within_5min_count,
        sl_within_5min_pct=sl_within_5min_count / sl_trade_count if sl_trade_count else 0.0,
        mean_spread_cost_r=mean_spread_cost_r,
        win_rate_net_after_tax=win_rate_net_after_tax,
        monte_carlo_ruin_probability=monte_carlo_ruin,
        by_year=by_year,
        by_regime=by_regime,
    )


@dataclass(frozen=True)
class PorteAVerdict:
    """Porte A ("gate A", the acceptance gate): a strategy only counts as
    validated if it clears every one of these on the held-out test period,
    with the confidence interval corrected for how many strategies/trials
    were tested in total (Bonferroni: dividing the 5% false-positive budget
    by `n_trials` before computing the interval) -- so testing 3 strategies
    doesn't let one through by chance at the nominal 95% level.
    """

    passed: bool
    trade_count: int
    min_trade_count: int
    expectancy_r_net_after_tax: float
    confidence_level: float
    n_trials_corrected_for: int
    ci_corrected: tuple[float, float]
    reasons: list[str]


def evaluate_porte_a(
    trades: list[Trade],
    metrics: BacktestMetrics,
    *,
    n_trials: int,
    rng_seed: int,
    min_trade_count: int = 300,
    bootstrap_resamples: int = 2000,
) -> PorteAVerdict:
    reasons: list[str] = []
    if metrics.trade_count < min_trade_count:
        reasons.append(f"only {metrics.trade_count} trades, need >= {min_trade_count}")
    if metrics.expectancy_r_net_after_tax <= 0:
        reasons.append("net expectancy is not positive")

    alpha = 0.05 / max(n_trials, 1)
    confidence = 1 - alpha
    net_after_tax_r = [float(t.pnl.net_r_after_costs) for t in trades]
    ci = bootstrap_ci(net_after_tax_r, rng_seed, bootstrap_resamples, confidence=confidence)
    if not (ci[0] > 0 or ci[1] < 0):
        reasons.append(f"{confidence * 100:.2f}% CI {ci} does not exclude zero")

    return PorteAVerdict(
        passed=not reasons,
        trade_count=metrics.trade_count,
        min_trade_count=min_trade_count,
        expectancy_r_net_after_tax=metrics.expectancy_r_net_after_tax,
        confidence_level=confidence,
        n_trials_corrected_for=n_trials,
        ci_corrected=ci,
        reasons=reasons,
    )
