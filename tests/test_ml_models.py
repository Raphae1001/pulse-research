from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from pulse.ml.models import (
    SimilarSituationsModel,
    build_baseline_model,
    build_lightgbm_model,
)

RNG = np.random.default_rng(20261112)


def _synthetic_dataset(n: int = 200):
    # A feature that's genuinely predictive, plus noise -- just enough
    # signal that a fitted model should beat chance, without needing a
    # perfect separator.
    x1 = RNG.normal(size=n)
    noise = RNG.normal(scale=0.5, size=n)
    y = (x1 + noise > 0).astype(int)
    features = np.column_stack([x1, RNG.normal(size=n), RNG.normal(size=n)])
    return features, y


class TestBaselineModel:
    def test_fits_and_predicts_probabilities_in_range(self):
        features, labels = _synthetic_dataset()
        model = build_baseline_model()
        model.fit(features, labels)
        proba = model.predict_proba(features)[:, 1]
        assert proba.shape == (len(labels),)
        assert (proba >= 0).all() and (proba <= 1).all()

    def test_learns_something_better_than_chance_on_separable_data(self):
        features, labels = _synthetic_dataset()
        model = build_baseline_model()
        model.fit(features, labels)
        predictions = model.predict(features)
        accuracy = (predictions == labels).mean()
        assert accuracy > 0.6  # clearly better than a coin flip


class TestLightGBMModel:
    def test_fits_and_predicts_calibrated_probabilities(self):
        features, labels = _synthetic_dataset(300)
        model = build_lightgbm_model(cv=3)
        model.fit(features, labels)
        proba = model.predict_proba(features)[:, 1]
        assert proba.shape == (len(labels),)
        assert (proba >= 0).all() and (proba <= 1).all()


class TestSimilarSituationsModel:
    def test_predicts_the_mean_label_of_its_nearest_neighbors(self):
        # Two tight clusters: one all-positive, one all-negative, far
        # apart -- a query right in the positive cluster should find
        # mostly-positive neighbors.
        positive_cluster = RNG.normal(loc=10.0, scale=0.1, size=(20, 2))
        negative_cluster = RNG.normal(loc=-10.0, scale=0.1, size=(20, 2))
        features = np.vstack([positive_cluster, negative_cluster])
        labels = np.array([1] * 20 + [0] * 20)
        timestamps = pd.DatetimeIndex(
            [datetime(2026, 1, 1, tzinfo=UTC) + timedelta(hours=i) for i in range(40)]
        )

        model = SimilarSituationsModel(k=5).fit(features, labels, timestamps)
        query = np.array([[10.0, 0.0]])
        [prediction] = model.predict(query)

        assert prediction.n_neighbors == 5
        assert prediction.probability == pytest.approx(1.0)

    def test_counts_independent_episodes_not_just_raw_neighbor_count(self):
        # 5 neighbors, but only 2 of them are more than the gap apart --
        # the rest cluster together in time, so should count as 1
        # episode, giving 2 independent episodes total, not 5.
        features = np.zeros((5, 2))
        labels = np.array([1, 1, 1, 0, 0])
        base = datetime(2026, 1, 1, tzinfo=UTC)
        timestamps = pd.DatetimeIndex(
            [base, base + timedelta(minutes=5), base + timedelta(minutes=10),
             base + timedelta(days=5), base + timedelta(days=5, minutes=5)]
        )
        model = SimilarSituationsModel(k=5, episode_gap_minutes=240).fit(
            features, labels, timestamps
        )
        [prediction] = model.predict(np.array([[0.0, 0.0]]))
        assert prediction.n_neighbors == 5
        assert prediction.n_independent_episodes == 2

    def test_predict_before_fit_raises(self):
        model = SimilarSituationsModel(k=3)
        with pytest.raises(RuntimeError):
            model.predict(np.zeros((1, 2)))
