from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from pulse.ml.labels import LabeledCandidate
from pulse.ml.threshold_report import (
    DEFAULT_THRESHOLDS,
    MIN_TRADES,
    MIN_WIN_RATE,
    build_threshold_report,
)
from pulse.strategy.backtest import bootstrap_ci
from pulse.strategy.signals import CandidateSignal

START = datetime(2024, 1, 1, tzinfo=UTC)


def _candidate(i: int, *, hit_tp: bool, risk_ils: float = 150.0) -> LabeledCandidate:
    ts = START + timedelta(hours=i)
    return LabeledCandidate(
        candidate=CandidateSignal(
            ts=pd.Timestamp(ts), strategy="trend_pullback", direction="buy",
            entry_price=100.0, stop_distance=1.0, reason="test",
        ),
        execution_ts=pd.Timestamp(ts), entry_price=100.0, direction="buy", stop_distance=1.0,
        take_profit_r=1.67, outcome="tp" if hit_tp else "sl", exit_ts=pd.Timestamp(ts),
        r_multiple_gross=1.67 if hit_tp else -1.0, r_multiple_net=1.5 if hit_tp else -1.0,
        hit_tp=hit_tp, risk_ils=risk_ils,
    )


class TestBuildThresholdReport:
    def test_rejects_misaligned_inputs(self):
        candidates = [_candidate(0, hit_tp=True)]
        with pytest.raises(ValueError, match="row-aligned"):
            build_threshold_report(
                candidates, np.array([0.5, 0.6]), regimes=["trend"], thresholds=(0.5,)
            )

    def test_nan_oof_candidates_are_excluded_from_every_threshold(self):
        candidates = [_candidate(i, hit_tp=True) for i in range(5)]
        oof_proba = np.array([np.nan, 0.9, 0.9, 0.9, 0.9])

        report = build_threshold_report(
            candidates, oof_proba, regimes=["trend"] * 5, thresholds=(0.5,)
        )

        assert report.results[0].trade_count == 4  # the NaN one never counted

    def test_higher_threshold_selects_fewer_but_not_more_trades(self):
        n = 500
        rng = np.random.default_rng(1)
        proba = rng.uniform(0, 1, size=n)
        # Genuinely informative: higher proba really does mean more likely to hit TP.
        hit_tp = rng.uniform(0, 1, size=n) < proba
        candidates = [_candidate(i, hit_tp=bool(hit_tp[i])) for i in range(n)]

        report = build_threshold_report(
            candidates, proba, regimes=["trend"] * n, thresholds=DEFAULT_THRESHOLDS
        )

        counts = [r.trade_count for r in report.results]
        assert counts == sorted(counts, reverse=True)
        win_rates = [r.win_rate for r in report.results if r.trade_count > 0]
        assert win_rates == sorted(win_rates)  # a higher threshold should mean a higher win rate

    def test_expectancy_ils_net_uses_each_candidates_own_risk_ils(self):
        candidates = [
            _candidate(i, hit_tp=True, risk_ils=150.0) for i in range(60)
        ] + [_candidate(i + 60, hit_tp=False, risk_ils=150.0) for i in range(40)]
        proba = np.array([0.9] * 60 + [0.9] * 40)

        report = build_threshold_report(
            candidates, proba, regimes=["trend"] * 100, thresholds=(0.5,)
        )
        result = report.results[0]

        expected_r = (60 * 1.5 + 40 * -1.0) / 100
        assert result.expectancy_r_net == pytest.approx(expected_r)
        assert result.expectancy_ils_net == pytest.approx(expected_r * 150.0)

    def test_by_year_and_by_regime_breakdowns_partition_the_selected_trades(self):
        candidates = []
        for i in range(120):
            ts = (
                datetime(2023, 6, 1, tzinfo=UTC) if i % 2 == 0
                else datetime(2024, 6, 1, tzinfo=UTC)
            ) + timedelta(hours=i)
            candidates.append(
                LabeledCandidate(
                    candidate=CandidateSignal(
                        ts=pd.Timestamp(ts), strategy="trend_pullback", direction="buy",
                        entry_price=100.0, stop_distance=1.0, reason="test",
                    ),
                    execution_ts=pd.Timestamp(ts), entry_price=100.0, direction="buy",
                    stop_distance=1.0, take_profit_r=1.67, outcome="tp",
                    exit_ts=pd.Timestamp(ts), r_multiple_gross=1.67, r_multiple_net=1.5,
                    hit_tp=True, risk_ils=150.0,
                )
            )
        regimes = ["trend" if i % 3 == 0 else "range" for i in range(120)]
        proba = np.full(120, 0.9)

        report = build_threshold_report(candidates, proba, regimes=regimes, thresholds=(0.5,))
        result = report.results[0]

        assert sum(g.trade_count for g in result.by_year.values()) == result.trade_count
        assert sum(g.trade_count for g in result.by_regime.values()) == result.trade_count
        assert set(result.by_regime.keys()) <= {"trend", "range"}

    def test_clears_the_bar_requires_all_four_conditions(self):
        n = 200
        hit_tp = [True] * 150 + [False] * 50  # 75% win rate, clearly positive expectancy
        candidates = [_candidate(i, hit_tp=hit_tp[i]) for i in range(n)]
        proba = np.full(n, 0.9)

        report = build_threshold_report(candidates, proba, regimes=["trend"] * n, thresholds=(0.5,))
        result = report.results[0]

        assert result.trade_count >= MIN_TRADES
        assert result.win_rate >= MIN_WIN_RATE
        assert result.expectancy_r_net > 0
        assert result.clears_the_bar

    def test_does_not_clear_the_bar_with_too_few_trades(self):
        candidates = [_candidate(i, hit_tp=True) for i in range(10)]
        proba = np.full(10, 0.9)

        report = build_threshold_report(
            candidates, proba, regimes=["trend"] * 10, thresholds=(0.5,)
        )

        assert not report.results[0].clears_the_bar
        assert not report.any_threshold_clears_the_bar

    def test_does_not_clear_the_bar_with_a_losing_expectancy(self):
        n = 200
        hit_tp = [True] * 80 + [False] * 120  # below 45% win rate
        candidates = [_candidate(i, hit_tp=hit_tp[i]) for i in range(n)]
        proba = np.full(n, 0.9)

        report = build_threshold_report(candidates, proba, regimes=["trend"] * n, thresholds=(0.5,))

        assert not report.results[0].clears_the_bar

    def test_top_features_pass_through_unchanged(self):
        candidates = [_candidate(0, hit_tp=True)]
        report = build_threshold_report(
            candidates, np.array([0.9]), regimes=["trend"], thresholds=(0.5,),
            top_features=[("ctx_atr", 0.3), ("ctx_regime_trend", 0.2)],
        )
        assert report.top_features == [("ctx_atr", 0.3), ("ctx_regime_trend", 0.2)]


def _candidate_at(ts, *, hit_tp: bool, r_multiple_net: float) -> LabeledCandidate:
    return LabeledCandidate(
        candidate=CandidateSignal(
            ts=pd.Timestamp(ts), strategy="trend_pullback", direction="buy",
            entry_price=100.0, stop_distance=1.0, reason="test",
        ),
        execution_ts=pd.Timestamp(ts), entry_price=100.0, direction="buy", stop_distance=1.0,
        take_profit_r=1.67, outcome="tp" if hit_tp else "sl", exit_ts=pd.Timestamp(ts),
        r_multiple_gross=1.67 if hit_tp else -1.0, r_multiple_net=r_multiple_net,
        hit_tp=hit_tp, risk_ils=150.0,
    )


class TestStricterBar:
    def test_a_result_that_clears_the_default_bar_can_fail_a_stricter_min_trades(self):
        n = 200
        hit_tp = [True] * 150 + [False] * 50  # 75% win rate, positive expectancy
        candidates = [
            _candidate_at(START + timedelta(hours=i), hit_tp=hit_tp[i],
                           r_multiple_net=1.5 if hit_tp[i] else -1.0)
            for i in range(n)
        ]
        proba = np.full(n, 0.9)

        lenient = build_threshold_report(
            candidates, proba, regimes=["trend"] * n, thresholds=(0.5,)
        )
        strict = build_threshold_report(
            candidates, proba, regimes=["trend"] * n, thresholds=(0.5,), min_trades=300,
        )

        assert lenient.results[0].clears_the_bar
        assert not strict.results[0].clears_the_bar

    def test_a_tighter_bootstrap_confidence_can_flip_a_borderline_result(self):
        n = 150
        hit_tp = [True] * 90 + [False] * 60  # 60% win rate
        candidates = [
            _candidate_at(START + timedelta(hours=i), hit_tp=hit_tp[i],
                           r_multiple_net=0.3 if hit_tp[i] else -1.0)
            for i in range(n)
        ]
        proba = np.full(n, 0.9)

        at_95 = build_threshold_report(
            candidates, proba, regimes=["trend"] * n, thresholds=(0.5,), min_trades=100,
        )
        at_bonferroni_12 = build_threshold_report(
            candidates, proba, regimes=["trend"] * n, thresholds=(0.5,), min_trades=100,
            bootstrap_confidence=1 - 0.05 / 12,
        )

        ci_95 = at_95.results[0].bootstrap_ci_95_r_net
        ci_corrected = at_bonferroni_12.results[0].bootstrap_ci_95_r_net
        assert ci_corrected[1] - ci_corrected[0] > ci_95[1] - ci_95[0]  # wider interval

    def test_requires_positive_expectancy_in_a_minimum_fraction_of_years(self):
        # 3 years: 2 clearly positive, 1 clearly negative -- 2/3 = 66.7%.
        candidates = []
        for year_offset, hit_tp_rate in [(0, 0.8), (1, 0.8), (2, 0.1)]:
            for i in range(100):
                ts = datetime(2024 + year_offset, 1, 1, tzinfo=UTC) + timedelta(hours=i)
                hit = i < 100 * hit_tp_rate
                candidates.append(
                    _candidate_at(ts, hit_tp=hit, r_multiple_net=1.5 if hit else -1.0)
                )
        proba = np.full(len(candidates), 0.9)

        no_year_check = build_threshold_report(
            candidates, proba, regimes=["trend"] * len(candidates), thresholds=(0.5,),
        )
        with_year_check_60pct = build_threshold_report(
            candidates, proba, regimes=["trend"] * len(candidates), thresholds=(0.5,),
            min_fraction_years_positive=0.6,
        )
        with_year_check_80pct = build_threshold_report(
            candidates, proba, regimes=["trend"] * len(candidates), thresholds=(0.5,),
            min_fraction_years_positive=0.8,
        )

        assert no_year_check.results[0].clears_the_bar
        assert with_year_check_60pct.results[0].clears_the_bar  # 2/3 = 66.7% >= 60%
        assert not with_year_check_80pct.results[0].clears_the_bar  # 66.7% < 80%

    def test_bonferroni_corrected_confidence_matches_standard_formula(self):
        values = [0.5, -1.0, 1.2, -1.0, 0.8, -1.0, 1.5, -1.0] * 10
        n_trials = 12
        corrected = 1 - 0.05 / n_trials
        ci = bootstrap_ci(values, rng_seed=1, confidence=corrected)
        assert ci[0] < ci[1]
        # Wider than the uncorrected 95% CI on the same data.
        ci_uncorrected = bootstrap_ci(values, rng_seed=1, confidence=0.95)
        assert (ci[1] - ci[0]) > (ci_uncorrected[1] - ci_uncorrected[0])
