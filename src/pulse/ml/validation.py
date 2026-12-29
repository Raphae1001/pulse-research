"""Purged walk-forward validation with embargo -- the ONLY mechanism
enforcing "never train on data that could leak information about the period
being evaluated" for all 3 model families in `pulse.ml.models` (none of
them do their own temporal filtering, by that module's own design: a KNN
model, in particular, only ever matches genuinely past neighbors because
its own training set is built this way one level up).

Chronological walk-forward, not K-fold (no future leakage is allowed,
and a plain K-fold would let a "past" fold be evaluated with
a model trained partly on "future" folds): the full labeled candidate
set is split into `n_splits` contiguous, equal-width TEST windows
covering the whole period in order. Each fold's TRAIN set is every
candidate generated before that window -- expanding-window, so fold i
sees strictly more history than fold i-1.

Two corrections on top of that naive split, both needed because each
candidate's label depends on a WINDOW of future bars (its entry up to
its triple-barrier exit), not a single point in time:

- Purge: within a fold's train set, drop any candidate whose OWN
  outcome window (`execution_ts` -> `exit_ts`) reaches into or past
  that fold's test window. Without this, a "training" example's label
  was computed using bars that are inside the period being evaluated
  -- a direct leak, even though the candidate itself was generated
  before the test window starts.
- Embargo: additionally drop training candidates generated in the
  `embargo` period immediately after any EARLIER fold's test window
  ends. As the expanding window grows, each previous test window
  eventually becomes part of train -- the embargo guards the newly
  absorbed boundary against serial correlation (the market's own
  autocorrelation) leaking the just-tested period's structure into
  training the next time it's used, the standard purged-CV embargo
  (Lopez de Prado).
"""

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score

from pulse.ml.labels import LabeledCandidate


@dataclass(frozen=True)
class WalkForwardFold:
    fold_index: int
    train_indices: np.ndarray
    test_indices: np.ndarray
    test_start: pd.Timestamp
    test_end: pd.Timestamp


def purged_walk_forward_splits(
    candidates: list[LabeledCandidate],
    *,
    n_splits: int,
    embargo: pd.Timedelta,
) -> list[WalkForwardFold]:
    """Produces `n_splits` TEST folds, each preceded by an expanding
    TRAIN set. The very first segment of the full period -- before
    `boundaries[1]` -- is reserved purely as warm-up training data and
    never itself tested on (fold 0 would otherwise start with an
    empty, by-construction-degenerate train set): `n_splits + 1`
    equal-width segments span the full period, the first is warm-up
    only, and the remaining `n_splits` are the test folds in order.
    """
    if n_splits < 1:
        raise ValueError("n_splits must be >= 1")
    if len(candidates) < n_splits + 2:
        raise ValueError(
            f"not enough candidates ({len(candidates)}) for {n_splits} split(s) "
            "plus an initial warm-up training segment"
        )

    generation_ts = pd.DatetimeIndex([c.execution_ts for c in candidates])
    exit_ts = pd.DatetimeIndex([c.exit_ts for c in candidates])

    full_start, full_end = generation_ts.min(), generation_ts.max()
    boundaries = pd.date_range(full_start, full_end, periods=n_splits + 2)

    folds = []
    for i in range(n_splits):
        test_start, test_end = boundaries[i + 1], boundaries[i + 2]
        is_last = i == n_splits - 1
        in_test = (generation_ts >= test_start) & (
            generation_ts <= test_end if is_last else generation_ts < test_end
        )
        test_indices = np.flatnonzero(in_test)

        before_test = generation_ts < test_start
        not_purged = exit_ts < test_start  # outcome fully resolved before the test window starts

        in_any_prior_embargo = np.zeros(len(candidates), dtype=bool)
        for j in range(i):
            prior_test_end = boundaries[j + 2]
            in_any_prior_embargo |= (generation_ts >= prior_test_end) & (
                generation_ts < prior_test_end + embargo
            )

        is_train = before_test & not_purged & ~in_any_prior_embargo
        train_indices = np.flatnonzero(is_train)

        folds.append(
            WalkForwardFold(
                fold_index=i, train_indices=train_indices, test_indices=test_indices,
                test_start=test_start, test_end=test_end,
            )
        )
    return folds


@dataclass(frozen=True)
class FoldResult:
    fold_index: int
    test_start: pd.Timestamp
    test_end: pd.Timestamp
    n_train: int
    n_test: int
    accuracy: float
    log_loss: float | None  # None if a fold's test set is single-class (undefined)
    brier_score: float
    auc: float | None  # None if a fold's test set is single-class (undefined)
    mean_r_multiple_net: float  # business-relevant: actual R achieved on the test fold's trades


# (X_train, y_train, ts_train, X_test) -> predicted P(hit_tp) for each test row.
FitPredict = Callable[[np.ndarray, np.ndarray, pd.DatetimeIndex, np.ndarray], np.ndarray]


def _fit_predict_each_fold(
    fit_predict: FitPredict,
    candidates: list[LabeledCandidate],
    features: pd.DataFrame,
    *,
    n_splits: int,
    embargo: pd.Timedelta,
    min_fold_size: int,
):
    """Shared by `evaluate_walk_forward` and `oof_predictions_walk_forward`:
    runs `fit_predict` fresh on each non-skipped fold's own train set
    (never reusing a fit across folds -- that would itself leak later
    folds' influence into earlier ones via shared model state) and
    yields `(fold, y_test, proba)`. Folds with fewer than
    `min_fold_size` train or test rows, or a single-class training
    set, are skipped -- there is nothing meaningful to fit there.
    """
    if len(features) != len(candidates):
        raise ValueError("features must be row-aligned with candidates (same length)")

    X = features.to_numpy()
    y = np.array([float(c.hit_tp) for c in candidates])
    ts = pd.DatetimeIndex([c.execution_ts for c in candidates])

    for fold in purged_walk_forward_splits(candidates, n_splits=n_splits, embargo=embargo):
        if len(fold.train_indices) < min_fold_size or len(fold.test_indices) < min_fold_size:
            continue
        y_train, y_test = y[fold.train_indices], y[fold.test_indices]
        if len(np.unique(y_train)) < 2:
            continue  # nothing to learn: every training label is the same class

        proba = fit_predict(
            X[fold.train_indices], y_train, ts[fold.train_indices], X[fold.test_indices]
        )
        yield fold, y_test, proba


def oof_predictions_walk_forward(
    fit_predict: FitPredict,
    candidates: list[LabeledCandidate],
    features: pd.DataFrame,
    *,
    n_splits: int,
    embargo: pd.Timedelta,
    min_fold_size: int = 10,
) -> np.ndarray:
    """Pools every fold's TEST predictions into one array aligned with
    `candidates` (`pulse.ml.threshold_report` needs each
    validation candidate's own out-of-fold prediction, not a per-fold
    summary) -- each candidate gets at most one prediction, from
    whichever fold tested it. A candidate from the warm-up segment, or
    from a skipped fold, is `NaN`: never tested OOF, so it must not be
    counted as either a hit or a miss in a threshold report.
    """
    pooled = np.full(len(candidates), np.nan)
    for fold, _, proba in _fit_predict_each_fold(
        fit_predict, candidates, features,
        n_splits=n_splits, embargo=embargo, min_fold_size=min_fold_size,
    ):
        pooled[fold.test_indices] = proba
    return pooled


def evaluate_walk_forward(
    fit_predict: FitPredict,
    candidates: list[LabeledCandidate],
    features: pd.DataFrame,
    *,
    n_splits: int,
    embargo: pd.Timedelta,
    min_fold_size: int = 10,
) -> list[FoldResult]:
    """Runs `fit_predict` fresh on each fold's own train set and scores
    it on that fold's test set. `features` must be row-aligned with
    `candidates` (`features.iloc[k]` <-> `candidates[k]`).

    Folds with fewer than `min_fold_size` train or test rows, or whose
    test set is single-outcome after purging, are skipped (reported
    missing from the result list, not silently padded) -- there is
    nothing meaningful to fit or score otherwise.
    """
    r_multiples = np.array([c.r_multiple_net for c in candidates])

    results = []
    for fold, y_test, proba in _fit_predict_each_fold(
        fit_predict, candidates, features,
        n_splits=n_splits, embargo=embargo, min_fold_size=min_fold_size,
    ):
        predicted = (proba >= 0.5).astype(float)

        single_class_test = len(np.unique(y_test)) < 2
        results.append(
            FoldResult(
                fold_index=fold.fold_index, test_start=fold.test_start, test_end=fold.test_end,
                n_train=len(fold.train_indices), n_test=len(fold.test_indices),
                accuracy=float((predicted == y_test).mean()),
                log_loss=None if single_class_test else float(log_loss(y_test, proba)),
                brier_score=float(brier_score_loss(y_test, proba)),
                auc=None if single_class_test else float(roc_auc_score(y_test, proba)),
                mean_r_multiple_net=float(r_multiples[fold.test_indices].mean()),
            )
        )
    return results
