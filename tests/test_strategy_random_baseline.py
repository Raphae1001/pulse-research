from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from pulse.strategy.random_baseline import (
    BaselineComparison,
    BaselineDrawSummary,
    generate_random_candidates,
)


def _trending_ohlc(n: int) -> pd.DataFrame:
    idx = pd.DatetimeIndex(
        [datetime(2024, 1, 1, tzinfo=UTC) + timedelta(minutes=5 * i) for i in range(n)]
    )
    price = [100.0 + 0.01 * i for i in range(n)]
    return pd.DataFrame(
        {
            "open": price,
            "high": [p + 0.5 for p in price],
            "low": [p - 0.5 for p in price],
            "close": price,
        },
        index=idx,
    )


def test_generate_random_candidates_is_deterministic_given_the_same_seed():
    trigger = _trending_ohlc(500)
    a = generate_random_candidates(trigger, n=20, rng_seed=1)
    b = generate_random_candidates(trigger, n=20, rng_seed=1)
    assert [c.ts for c in a] == [c.ts for c in b]
    assert [c.direction for c in a] == [c.direction for c in b]


def test_generate_random_candidates_respects_count_and_no_duplicate_timestamps():
    trigger = _trending_ohlc(500)
    candidates = generate_random_candidates(trigger, n=30, rng_seed=2)
    assert len(candidates) == 30
    ts_values = [c.ts for c in candidates]
    assert len(set(ts_values)) == 30  # no replacement
    assert ts_values == sorted(ts_values)  # returned in chronological order


def test_generate_random_candidates_draws_both_directions_given_enough_n():
    trigger = _trending_ohlc(500)
    candidates = generate_random_candidates(trigger, n=100, rng_seed=3)
    directions = {c.direction for c in candidates}
    assert directions == {"long", "short"}


def test_generate_random_candidates_rejects_more_than_available_bars():
    trigger = _trending_ohlc(50)  # most eaten by the ATR(14) warmup
    with pytest.raises(ValueError, match="not enough valid bars"):
        generate_random_candidates(trigger, n=10_000, rng_seed=1)


def test_baseline_comparison_percentile_rank_and_summary_stats():
    draws = [BaselineDrawSummary(expectancy_r_gross=r, trade_count=10) for r in [-1, 0, 1, 2]]
    comparison = BaselineComparison(real_expectancy_r_gross=0.0, draws=draws)

    assert comparison.mean_gross == pytest.approx(0.5)
    assert comparison.percentile_rank == pytest.approx(2 / 4)  # -1 and 0 are <= 0.0


def test_baseline_comparison_percentile_rank_flags_a_clear_left_tail_outlier():
    draws = [BaselineDrawSummary(expectancy_r_gross=r, trade_count=10) for r in range(100)]
    comparison = BaselineComparison(real_expectancy_r_gross=-50.0, draws=draws)
    assert comparison.percentile_rank == 0.0
