import math
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pandas as pd
import pytest

from pulse.strategy.backtest import (
    Trade,
    _merge_independent_episodes,
    bootstrap_ci,
    compute_metrics,
    evaluate_porte_a,
    monte_carlo_ruin_probability,
    purged_walk_forward_splits,
    run_strategy,
)
from pulse.strategy.costs import CostModel, apply_costs


def _ts(day: int, hour: int = 10, minute: int = 0) -> pd.Timestamp:
    return pd.Timestamp(datetime(2024, 1, day, hour, minute, tzinfo=UTC))


def _trade(ts_start: pd.Timestamp, ts_end: pd.Timestamp, r: float = 1.0) -> Trade:
    pnl = apply_costs(
        CostModel(),
        r_multiple_gross=Decimal(str(r)),
        stop_distance_usd=Decimal("5"),
        position_size_oz=Decimal("1"),
        exit_was_stopped=r < 0,
    )
    return Trade(
        ts=ts_start,
        exit_ts=ts_end,
        strategy="trend_pullback",
        direction="long",
        outcome="tp" if r > 0 else "sl",
        regime="trend",
        r_multiple_gross=r,
        pnl=pnl,
    )


def test_purged_walk_forward_splits_respect_the_embargo_and_tile_the_range():
    splits = purged_walk_forward_splits(
        date(2024, 1, 1),
        date(2024, 4, 30),
        train_days=30,
        validation_days=10,
        test_days=10,
        embargo_days=3,
    )

    assert len(splits) >= 1
    first = splits[0]
    assert first.train == (date(2024, 1, 1), date(2024, 1, 30))
    # at least `embargo_days` clear days between train end and validation start
    gap_before_validation = (first.validation[0] - first.train[1]).days
    assert gap_before_validation >= 3 + 1  # +1 because both ends are inclusive
    gap_before_test = (first.test[0] - first.validation[1]).days
    assert gap_before_test >= 3 + 1

    # folds never overlap
    for a, b in zip(splits, splits[1:], strict=False):
        assert b.train[0] > a.test[1]


def test_purged_walk_forward_splits_rejects_too_small_an_embargo():
    with pytest.raises(ValueError, match="embargo"):
        purged_walk_forward_splits(
            date(2024, 1, 1),
            date(2024, 2, 1),
            train_days=10,
            validation_days=5,
            test_days=5,
            embargo_days=0,
        )


def test_merge_independent_episodes_counts_overlapping_trades_as_one():
    trades = [
        _trade(_ts(1, 10), _ts(1, 14)),
        _trade(_ts(1, 12), _ts(1, 16)),  # overlaps the first
        _trade(_ts(2, 9), _ts(2, 11)),  # a separate episode
    ]
    assert _merge_independent_episodes(trades) == 2


def test_compute_metrics_on_no_trades_is_well_defined():
    metrics = compute_metrics([], rng_seed=1)
    assert metrics.trade_count == 0
    assert metrics.profit_factor_net_after_tax is None


def test_compute_metrics_is_deterministic_given_the_same_seed():
    trades = [_trade(_ts(d), _ts(d, 11), r=1.0 if d % 2 == 0 else -1.0) for d in range(1, 15)]

    first = compute_metrics(trades, rng_seed=42)
    second = compute_metrics(trades, rng_seed=42)

    assert first == second


def test_compute_metrics_bootstrap_ci_changes_with_a_different_seed():
    # Distinct, non-repeating R values so resampling noise actually
    # shows up in the percentile estimate rather than landing on the
    # same coarse bin by coincidence (as a small set of repeated values
    # could).
    trades = [_trade(_ts(d), _ts(d, 11), r=((-1) ** d) * (0.3 + 0.11 * d)) for d in range(1, 15)]

    a = compute_metrics(trades, rng_seed=1)
    b = compute_metrics(trades, rng_seed=2)

    assert a.bootstrap_ci_95_r_net_after_tax != b.bootstrap_ci_95_r_net_after_tax


def test_compute_metrics_breaks_down_by_year_and_regime():
    trade_2023 = _trade(
        pd.Timestamp(datetime(2023, 6, 1, tzinfo=UTC)),
        pd.Timestamp(datetime(2023, 6, 1, 11, tzinfo=UTC)),
        r=1.0,
    )
    trade_2024 = _trade(_ts(1), _ts(1, 11), r=-1.0)

    metrics = compute_metrics([trade_2023, trade_2024], rng_seed=1)

    assert set(metrics.by_year) == {2023, 2024}
    assert metrics.by_year[2023].trade_count == 1
    assert set(metrics.by_regime) == {"trend"}


def test_compute_metrics_reports_how_fast_stop_losses_closed():
    fast = _trade(_ts(1, 10, 0), _ts(1, 10, 1), r=-1.0)  # 1 min
    also_fast = _trade(_ts(2, 10, 0), _ts(2, 10, 0) + timedelta(minutes=3), r=-1.0)  # 3 min
    slow = _trade(_ts(3, 10, 0), _ts(3, 10, 0) + timedelta(minutes=6), r=-1.0)  # 6 min
    slower = _trade(_ts(4, 10, 0), _ts(4, 10, 0) + timedelta(minutes=10), r=-1.0)  # 10 min
    a_win = _trade(_ts(5), _ts(5, 11), r=1.0)  # not a stop-loss at all

    metrics = compute_metrics([fast, also_fast, slow, slower, a_win], rng_seed=1)

    assert metrics.sl_trade_count == 4
    assert metrics.sl_within_2min_count == 1
    assert metrics.sl_within_2min_pct == pytest.approx(0.25)
    assert metrics.sl_within_5min_count == 2
    assert metrics.sl_within_5min_pct == pytest.approx(0.5)


def test_compute_metrics_sl_speed_is_well_defined_with_no_stop_losses():
    only_win = _trade(_ts(1), _ts(1, 11), r=1.0)
    metrics = compute_metrics([only_win], rng_seed=1)

    assert metrics.sl_trade_count == 0
    assert metrics.sl_within_2min_pct == 0.0
    assert metrics.sl_within_5min_pct == 0.0


def test_compute_metrics_reports_mean_spread_cost_in_r():
    trade = _trade(_ts(1), _ts(1, 11), r=1.0)
    metrics = compute_metrics([trade], rng_seed=1)
    assert metrics.mean_spread_cost_r == pytest.approx(float(trade.pnl.spread_cost_r))


def test_compute_metrics_reports_win_rate_net_after_tax():
    win = _trade(_ts(1), _ts(1, 11), r=1.0)
    loss = _trade(_ts(2), _ts(2, 11), r=-1.0)
    another_win = _trade(_ts(3), _ts(3, 11), r=1.0)

    metrics = compute_metrics([win, loss, another_win], rng_seed=1)

    assert metrics.win_rate_net_after_tax == pytest.approx(2 / 3)


def test_compute_metrics_win_rate_is_well_defined_with_no_trades():
    metrics = compute_metrics([], rng_seed=1)
    assert metrics.win_rate_net_after_tax == 0.0


def test_monte_carlo_ruin_probability_is_zero_when_every_trade_is_a_big_win():
    prob = monte_carlo_ruin_probability([100.0, 120.0, 90.0], rng_seed=1, n_trades=300)
    assert prob == 0.0


def test_monte_carlo_ruin_probability_is_one_when_every_trade_already_breaches_alone():
    prob = monte_carlo_ruin_probability([-250.0, -220.0], rng_seed=1, n_trades=300)
    assert prob == 1.0


def test_monte_carlo_ruin_probability_is_between_bounds_on_a_mixed_sample():
    # A realistic mixed sample where no single trade breaches the
    # threshold alone, but a long enough losing streak can.
    values = [60.0, -40.0, 60.0, -40.0, -40.0, 60.0, -40.0, -40.0]
    prob = monte_carlo_ruin_probability(
        values, rng_seed=1, n_trades=300, loss_threshold_ils=200.0
    )
    assert 0.0 < prob < 1.0


def test_monte_carlo_ruin_probability_is_deterministic_given_the_same_seed():
    values = [60.0, -40.0, 60.0, -40.0, -40.0]
    first = monte_carlo_ruin_probability(values, rng_seed=7, n_trades=300)
    second = monte_carlo_ruin_probability(values, rng_seed=7, n_trades=300)
    assert first == second


def test_monte_carlo_ruin_probability_is_nan_with_no_trades():
    assert math.isnan(monte_carlo_ruin_probability([], rng_seed=1))


def test_compute_metrics_wires_monte_carlo_ruin_probability():
    trades = [_trade(_ts(d), _ts(d, 11), r=1.0 if d % 2 == 0 else -1.0) for d in range(1, 15)]
    metrics = compute_metrics(trades, rng_seed=1, monte_carlo_trades=300)
    assert 0.0 <= metrics.monte_carlo_ruin_probability <= 1.0


def test_bootstrap_ci_widens_as_confidence_increases():
    values = [1.0, 1.1, 0.9, 1.05, 0.95, 1.2, 0.8, 1.0, 1.1, 0.9] * 5
    narrow = bootstrap_ci(values, rng_seed=1, confidence=0.95)
    wide = bootstrap_ci(values, rng_seed=1, confidence=0.999)
    assert wide[0] <= narrow[0]
    assert wide[1] >= narrow[1]


def test_porte_a_fails_on_too_few_trades():
    trades = [_trade(_ts(1), _ts(1, 11), r=1.0) for _ in range(10)]
    metrics = compute_metrics(trades, rng_seed=1)

    verdict = evaluate_porte_a(trades, metrics, n_trials=1, rng_seed=1, min_trade_count=300)

    assert not verdict.passed
    assert any("300" in r for r in verdict.reasons)


def test_porte_a_passes_with_enough_consistently_positive_trades():
    trades = [
        _trade(_ts(1 + i % 28, 10, i % 59), _ts(1 + i % 28, 10, (i % 59) + 1), r=1.0)
        for i in range(300)
    ]
    metrics = compute_metrics(trades, rng_seed=1)

    verdict = evaluate_porte_a(trades, metrics, n_trials=1, rng_seed=1, min_trade_count=300)

    assert verdict.passed
    assert verdict.ci_corrected[0] > 0


def test_porte_a_correction_for_more_trials_can_flip_a_borderline_result():
    # A small, noisy-but-positive sample: plausible to pass uncorrected
    # but the Bonferroni correction for many trials widens the interval
    # enough to swallow zero.
    rs = [1.0, -1.0, 1.0, 1.0, -1.0, 1.0, 1.0, -1.0, 1.0, 1.0] * 35  # 350 trades, net positive
    trades = [
        _trade(_ts(1 + i % 28, 10, i % 59), _ts(1 + i % 28, 10, (i % 59) + 1), r=r)
        for i, r in enumerate(rs)
    ]
    metrics = compute_metrics(trades, rng_seed=1)

    uncorrected = evaluate_porte_a(trades, metrics, n_trials=1, rng_seed=1, min_trade_count=300)
    corrected = evaluate_porte_a(trades, metrics, n_trials=10_000, rng_seed=1, min_trade_count=300)

    assert corrected.confidence_level > uncorrected.confidence_level
    # The corrected interval is at least as wide either side.
    assert corrected.ci_corrected[0] <= uncorrected.ci_corrected[0]
    assert corrected.ci_corrected[1] >= uncorrected.ci_corrected[1]


def test_run_strategy_rejects_an_unknown_strategy_name():
    idx = pd.DatetimeIndex([_ts(1)])
    df = pd.DataFrame({"open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0]}, index=idx)
    with pytest.raises(ValueError, match="unknown strategy"):
        run_strategy(df, df, strategy="not_a_real_strategy", cost_model=CostModel())
