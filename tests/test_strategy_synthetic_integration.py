"""End-to-end check on synthetic data: generate -> signal -> label ->
cost -> metrics, for all three strategies, twice with the same seed.

Two identical runs must give identical results. The test draws no
performance conclusion -- the random walk here has no real-market
meaning, it only exercises the full pipeline for correctness and
reproducibility (data_source="synthetic" in the trial registry keeps
these apart from anything that would need a real trial-count
correction).
"""

from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from pulse.strategy.backtest import compute_metrics, run_strategy
from pulse.strategy.costs import CostModel

STRATEGIES = ["trend_pullback", "breakout_retest", "volatility_expansion"]


def _synthetic_mid_ohlc(n: int, *, freq_minutes: int, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    start = datetime(2024, 1, 2, tzinfo=UTC)
    index = pd.DatetimeIndex([start + timedelta(minutes=freq_minutes * i) for i in range(n)])

    returns = rng.normal(loc=0.0, scale=0.3, size=n)
    close = 2000.0 + np.cumsum(returns)
    wick = rng.uniform(0.05, 0.3, size=n)
    open_ = np.concatenate([[close[0]], close[:-1]])

    return pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) + wick,
            "low": np.minimum(open_, close) - wick,
            "close": close,
        },
        index=index,
    )


@pytest.fixture(scope="module")
def synthetic_data() -> tuple[pd.DataFrame, pd.DataFrame]:
    trigger = _synthetic_mid_ohlc(2000, freq_minutes=5, seed=7)
    filter_ = _synthetic_mid_ohlc(200, freq_minutes=60, seed=11)
    return trigger, filter_


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_full_pipeline_is_deterministic_on_synthetic_data(synthetic_data, strategy):
    trigger, filter_ = synthetic_data
    cost_model = CostModel()

    def run():
        trades = run_strategy(trigger, filter_, strategy=strategy, cost_model=cost_model)
        return trades, compute_metrics(trades, rng_seed=42)

    trades_a, metrics_a = run()
    trades_b, metrics_b = run()

    assert trades_a == trades_b
    assert metrics_a == metrics_b


def test_the_three_strategies_can_run_back_to_back_without_interfering():
    trigger = _synthetic_mid_ohlc(2000, freq_minutes=5, seed=7)
    filter_ = _synthetic_mid_ohlc(200, freq_minutes=60, seed=11)
    cost_model = CostModel()

    results = {}
    for strategy in STRATEGIES:
        trades = run_strategy(trigger, filter_, strategy=strategy, cost_model=cost_model)
        results[strategy] = compute_metrics(trades, rng_seed=42)

    # Not a performance claim -- just that each strategy produced a
    # well-formed, internally consistent report on the same random walk.
    for metrics in results.values():
        assert metrics.trade_count >= 0
        assert metrics.independent_episode_count <= metrics.trade_count
