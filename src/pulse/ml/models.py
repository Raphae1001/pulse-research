"""Three model families, all predicting the SAME meta-labeling target
(`pulse.ml.labels.LabeledCandidate.hit_tp` -- did this candidate reach
TP before SL, after costs): a logistic-regression baseline, LightGBM
with isotonic calibration, and a K-nearest-neighbors "similar
situations" model. No deep learning in V1.

Point-in-time note: none of these models do their own temporal
filtering at predict time -- that discipline is enforced one level up,
by the purged walk-forward split (`pulse.ml.validation`) that trains
each model ONLY on data strictly before the period it is evaluated on.
A KNN model queried this way automatically only ever matches neighbors
strictly in the past, since nothing in its training set can be from
after the split boundary.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.calibration import CalibratedClassifierCV
from sklearn.linear_model import LogisticRegression
from sklearn.neighbors import NearestNeighbors
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

# Fixed, never re-rolled to chase a result -- same discipline as
# RNG_SEED elsewhere in this codebase (pulse.strategy.cli).
RANDOM_STATE = 20261112


def build_baseline_model() -> Pipeline:
    """Logistic regression -- the baseline."""
    return Pipeline(
        [
            ("scaler", StandardScaler()),
            ("logreg", LogisticRegression(max_iter=1000, random_state=RANDOM_STATE)),
        ]
    )


def build_lightgbm_model(*, cv: int = 3) -> CalibratedClassifierCV:
    """LightGBM with isotonic calibration."""
    base = LGBMClassifier(random_state=RANDOM_STATE, verbosity=-1)
    return CalibratedClassifierCV(base, method="isotonic", cv=cv)


DEFAULT_K_NEIGHBORS = 25
DEFAULT_EPISODE_GAP_MINUTES = 240


@dataclass(frozen=True)
class SimilarSituationsPrediction:
    probability: float
    n_neighbors: int
    n_independent_episodes: int


class SimilarSituationsModel:
    """K-nearest-neighbors "similar situations": finds the `k` most
    similar PAST candidates (by feature distance) and reports both how
    many neighbors agree AND how many of them are actually independent
    episodes, not the same stretch of market counted many times over.

    Standardizes features before computing distances (fit on the
    training set only, same scaler reused at predict time) -- found
    missing during the first real validation run on XAUUSD: PULSE's own
    feature set mixes wildly different raw scales (a 0/1 candlestick
    flag, an hour-of-day 0-23, an ADX 0-100, a minutes-until-macro-
    event that can run into the thousands), and without this, raw
    Euclidean distance is dominated by whichever column happens to
    have the largest numeric range, making "nearest neighbor" close to
    meaningless -- the real run's win rate actually DECREASED as the
    confidence threshold rose, the opposite of what a genuinely
    informative distance metric would produce.
    """

    def __init__(
        self, k: int = DEFAULT_K_NEIGHBORS, episode_gap_minutes: int = DEFAULT_EPISODE_GAP_MINUTES
    ) -> None:
        self.k = k
        self.episode_gap_minutes = episode_gap_minutes
        self._scaler = StandardScaler()
        self._nn = NearestNeighbors(n_neighbors=k)
        self._y: np.ndarray | None = None
        self._timestamps: pd.DatetimeIndex | None = None

    def fit(
        self, features: np.ndarray, labels: np.ndarray, timestamps: pd.DatetimeIndex
    ) -> "SimilarSituationsModel":
        self._nn.fit(self._scaler.fit_transform(features))
        self._y = np.asarray(labels)
        self._timestamps = timestamps
        return self

    def predict(self, features: np.ndarray) -> list[SimilarSituationsPrediction]:
        if self._y is None or self._timestamps is None:
            raise RuntimeError("fit() must be called before predict()")
        _, indices = self._nn.kneighbors(self._scaler.transform(features))
        results = []
        for row in indices:
            neighbor_labels = self._y[row]
            neighbor_ts = sorted(self._timestamps[row])
            results.append(
                SimilarSituationsPrediction(
                    probability=float(neighbor_labels.mean()),
                    n_neighbors=len(row),
                    n_independent_episodes=self._count_independent_episodes(neighbor_ts),
                )
            )
        return results

    def _count_independent_episodes(self, sorted_timestamps: list) -> int:
        if not sorted_timestamps:
            return 0
        gap = pd.Timedelta(minutes=self.episode_gap_minutes)
        episodes = 1
        last = sorted_timestamps[0]
        for ts in sorted_timestamps[1:]:
            if ts - last > gap:
                episodes += 1
            last = ts
        return episodes


# One `pulse.ml.validation.FitPredict`-shaped adapter per model
# family, so `evaluate_walk_forward` can drive all three identically
# despite their differing native fit/predict signatures.


def fit_predict_baseline(
    X_train: np.ndarray, y_train: np.ndarray, ts_train: pd.DatetimeIndex, X_test: np.ndarray
) -> np.ndarray:
    model = build_baseline_model().fit(X_train, y_train)
    return model.predict_proba(X_test)[:, 1]


def fit_predict_lightgbm(
    X_train: np.ndarray,
    y_train: np.ndarray,
    ts_train: pd.DatetimeIndex,
    X_test: np.ndarray,
    *,
    cv: int = 3,
) -> np.ndarray:
    model = build_lightgbm_model(cv=cv).fit(X_train, y_train)
    return model.predict_proba(X_test)[:, 1]


def fit_predict_similar_situations(
    X_train: np.ndarray,
    y_train: np.ndarray,
    ts_train: pd.DatetimeIndex,
    X_test: np.ndarray,
    *,
    k: int = DEFAULT_K_NEIGHBORS,
) -> np.ndarray:
    model = SimilarSituationsModel(k=min(k, len(X_train))).fit(X_train, y_train, ts_train)
    return np.array([p.probability for p in model.predict(X_test)])
