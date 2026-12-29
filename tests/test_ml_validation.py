from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from pulse.ml.models import fit_predict_baseline
from pulse.ml.validation import (
    evaluate_walk_forward,
    oof_predictions_walk_forward,
    purged_walk_forward_splits,
)
from pulse.strategy.signals import CandidateSignal

RNG = np.random.default_rng(20261115)
DEFAULT_START = datetime(2026, 1, 1, tzinfo=UTC)


def _candidate(ts: datetime, *, exit_ts: datetime, hit_tp: bool, r_multiple_net: float = 1.0):
    """A `LabeledCandidate`-shaped stand-in: only the fields
    `pulse.ml.validation` actually reads (`execution_ts`, `exit_ts`,
    `hit_tp`, `r_multiple_net`) need real values for these tests.
    """
    from pulse.ml.labels import LabeledCandidate

    return LabeledCandidate(
        candidate=CandidateSignal(
            ts=pd.Timestamp(ts), strategy="trend_pullback", direction="buy",
            entry_price=100.0, stop_distance=1.0, reason="test",
        ),
        execution_ts=pd.Timestamp(ts),
        entry_price=100.0, direction="buy", stop_distance=1.0, take_profit_r=1.67,
        outcome="tp" if hit_tp else "sl", exit_ts=pd.Timestamp(exit_ts),
        r_multiple_gross=1.67 if hit_tp else -1.0,
        r_multiple_net=r_multiple_net, hit_tp=hit_tp, risk_ils=150.0,
    )


def _evenly_spaced_candidates(
    n: int,
    *,
    start: datetime = DEFAULT_START,
    step: timedelta = timedelta(hours=1),
    hold: timedelta = timedelta(minutes=5),
):
    return [
        _candidate(start + i * step, exit_ts=start + i * step + hold, hit_tp=bool(i % 2))
        for i in range(n)
    ]


class TestPurgedWalkForwardSplits:
    def test_rejects_too_few_candidates_for_the_requested_splits(self):
        candidates = _evenly_spaced_candidates(3)
        with pytest.raises(ValueError, match="not enough candidates"):
            purged_walk_forward_splits(candidates, n_splits=5, embargo=pd.Timedelta(0))

    def test_splits_cover_the_period_after_the_warm_up_segment_without_overlapping(self):
        candidates = _evenly_spaced_candidates(100)
        folds = purged_walk_forward_splits(candidates, n_splits=4, embargo=pd.Timedelta(0))

        assert len(folds) == 4
        all_test_indices = [idx for fold in folds for idx in fold.test_indices]
        # The first 1/5 of the period (one of 5 equal segments: 1 warm-up +
        # 4 test folds) is reserved as warm-up training data and never
        # tested on; everything after that is tested exactly once.
        assert sorted(all_test_indices) == list(range(20, 100))
        for a, b in zip(folds, folds[1:], strict=False):
            assert a.test_end == b.test_start  # contiguous, no gap or overlap

    def test_train_set_is_always_strictly_before_its_own_test_window(self):
        candidates = _evenly_spaced_candidates(100)
        folds = purged_walk_forward_splits(candidates, n_splits=4, embargo=pd.Timedelta(0))

        for fold in folds:
            for idx in fold.train_indices:
                assert candidates[idx].execution_ts < fold.test_start
                assert candidates[idx].exit_ts < fold.test_start  # purge condition

    def test_train_set_grows_across_folds_expanding_window(self):
        candidates = _evenly_spaced_candidates(100)
        folds = purged_walk_forward_splits(candidates, n_splits=4, embargo=pd.Timedelta(0))

        sizes = [len(fold.train_indices) for fold in folds]
        assert sizes == sorted(sizes)  # non-decreasing
        assert sizes[0] < sizes[-1]

    def test_purge_drops_a_training_candidate_whose_outcome_window_reaches_into_the_test_fold(self):
        start = DEFAULT_START
        candidates = _evenly_spaced_candidates(20)
        # Candidate #9 is generated well before the midpoint test boundary,
        # but its outcome (exit_ts) is engineered to resolve deep inside
        # what will become the test window -- a would-be-training example
        # whose label actually depends on test-period bars.
        folds = purged_walk_forward_splits(candidates, n_splits=2, embargo=pd.Timedelta(0))
        test_start_fold1 = folds[1].test_start

        leaking = _candidate(
            start + timedelta(hours=9, minutes=30),
            exit_ts=test_start_fold1 + timedelta(hours=2),
            hit_tp=True,
        )
        candidates_with_leak = candidates[:9] + [leaking] + candidates[10:]
        folds_with_leak = purged_walk_forward_splits(
            candidates_with_leak, n_splits=2, embargo=pd.Timedelta(0)
        )

        assert 9 not in folds_with_leak[1].train_indices

    def test_embargo_drops_training_candidates_just_after_an_earlier_test_fold(self):
        candidates = _evenly_spaced_candidates(300, step=timedelta(minutes=10))
        no_embargo = purged_walk_forward_splits(candidates, n_splits=3, embargo=pd.Timedelta(0))
        with_embargo = purged_walk_forward_splits(
            candidates, n_splits=3, embargo=pd.Timedelta(hours=5)
        )

        # Fold 2's train set absorbs fold 1's former test window -- with a
        # 5h embargo, training candidates generated in the first 5h right
        # after fold 1's test_end must be excluded that weren't before.
        fold2_train_no_embargo = set(no_embargo[2].train_indices)
        fold2_train_with_embargo = set(with_embargo[2].train_indices)
        dropped = fold2_train_no_embargo - fold2_train_with_embargo
        assert dropped, "expected the embargo to drop at least one training candidate"

        prior_test_ends = [no_embargo[0].test_end, no_embargo[1].test_end]
        for idx in dropped:
            ts = candidates[idx].execution_ts
            assert any(end <= ts < end + pd.Timedelta(hours=5) for end in prior_test_ends)


class TestEvaluateWalkForward:
    def test_raises_if_features_are_not_row_aligned_with_candidates(self):
        candidates = _evenly_spaced_candidates(50)
        features = pd.DataFrame(RNG.normal(size=(49, 3)))
        with pytest.raises(ValueError, match="row-aligned"):
            evaluate_walk_forward(
                fit_predict_baseline, candidates, features,
                n_splits=3, embargo=pd.Timedelta(0),
            )

    def test_returns_one_result_per_fold_with_a_genuinely_predictive_feature(self):
        n = 400
        start = datetime(2026, 1, 1, tzinfo=UTC)
        x1 = RNG.normal(size=n)
        noise = RNG.normal(scale=0.3, size=n)
        hit_tp = (x1 + noise > 0)
        candidates = [
            _candidate(
                start + i * timedelta(hours=1),
                exit_ts=start + i * timedelta(hours=1) + timedelta(minutes=30),
                hit_tp=bool(hit_tp[i]),
            )
            for i in range(n)
        ]
        features = pd.DataFrame({"x1": x1, "noise_col": RNG.normal(size=n)})

        results = evaluate_walk_forward(
            fit_predict_baseline, candidates, features, n_splits=4, embargo=pd.Timedelta(0)
        )

        assert len(results) == 4
        assert all(r.accuracy > 0.55 for r in results)  # clearly better than chance
        assert all(0.0 <= r.brier_score <= 1.0 for r in results)
        assert all(r.n_train > 0 and r.n_test > 0 for r in results)

    def test_skips_folds_with_a_single_class_training_set(self):
        n = 60
        start = datetime(2026, 1, 1, tzinfo=UTC)
        # Every candidate in the first half (which will end up as fold 0's
        # training set) has the same outcome -- nothing to fit.
        candidates = [
            _candidate(
                start + i * timedelta(hours=1),
                exit_ts=start + i * timedelta(hours=1) + timedelta(minutes=30),
                hit_tp=True if i < 30 else bool(i % 2),
            )
            for i in range(n)
        ]
        features = pd.DataFrame(RNG.normal(size=(n, 2)))

        def constant_fit_predict(X_train, y_train, ts_train, X_test):
            return np.full(len(X_test), 0.5)

        results = evaluate_walk_forward(
            constant_fit_predict, candidates, features,
            n_splits=3, embargo=pd.Timedelta(0), min_fold_size=5,
        )
        assert all(r.fold_index != 0 for r in results)


class TestOofPredictionsWalkForward:
    def test_pools_one_prediction_per_tested_candidate_aligned_with_input_order(self):
        n = 400
        x1 = RNG.normal(size=n)
        hit_tp = x1 + RNG.normal(scale=0.3, size=n) > 0
        candidates = [
            _candidate(
                DEFAULT_START + i * timedelta(hours=1),
                exit_ts=DEFAULT_START + i * timedelta(hours=1) + timedelta(minutes=30),
                hit_tp=bool(hit_tp[i]),
            )
            for i in range(n)
        ]
        features = pd.DataFrame({"x1": x1})

        proba = oof_predictions_walk_forward(
            fit_predict_baseline, candidates, features, n_splits=4, embargo=pd.Timedelta(0)
        )

        assert len(proba) == n
        tested = ~np.isnan(proba)
        assert tested.sum() > 0
        assert np.all((proba[tested] >= 0) & (proba[tested] <= 1))
        # A genuinely predictive feature should beat chance OOF too.
        predicted = (proba[tested] >= 0.5).astype(float)
        actual = np.array([float(c.hit_tp) for c in candidates])[tested]
        assert (predicted == actual).mean() > 0.55

    def test_warm_up_segment_candidates_are_nan_never_tested(self):
        candidates = _evenly_spaced_candidates(100)
        features = pd.DataFrame(RNG.normal(size=(100, 2)))

        proba = oof_predictions_walk_forward(
            fit_predict_baseline, candidates, features, n_splits=4, embargo=pd.Timedelta(0)
        )

        assert np.isnan(proba[:20]).all()  # the reserved warm-up segment (see purged split test)
        assert not np.isnan(proba[20:]).any()
