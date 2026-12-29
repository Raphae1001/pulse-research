from dataclasses import dataclass
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from pulse.ml.shadow import ShadowModel, load_shadow_model, score_by_timestamp, score_feature_frame


@dataclass
class _FakePrediction:
    probability: float
    n_independent_episodes: int = 7


class _FakeModel:
    """Predicts 1.0 for a row whose first feature is positive, else 0.0."""

    def predict(self, X: np.ndarray) -> list[_FakePrediction]:
        return [_FakePrediction(probability=1.0 if row[0] > 0 else 0.0) for row in X]


class _FakeModelNoEpisodes:
    """A non-KNN model family: no `n_independent_episodes` concept at all."""

    def predict(self, X: np.ndarray) -> list[_FakePrediction]:
        return [
            type("P", (), {"probability": 1.0 if row[0] > 0 else 0.0})() for row in X
        ]


def _shadow() -> ShadowModel:
    return ShadowModel(
        model=_FakeModel(), feature_columns=["a", "b"], instrument="XAUUSD",
        trained_through="2026-11-01", k=25,
    )


class TestScoreFeatureFrame:
    def test_scores_every_complete_row(self):
        frame = pd.DataFrame({"a": [1.0, -1.0, 2.0], "b": [0.1, 0.2, 0.3]})
        result = score_feature_frame(_shadow(), frame)
        assert list(result["probability"]) == [1.0, 0.0, 1.0]
        assert list(result["n_episodes"]) == [7, 7, 7]

    def test_nan_for_a_row_missing_a_required_feature_value(self):
        frame = pd.DataFrame({"a": [1.0, np.nan], "b": [0.1, 0.2]})
        result = score_feature_frame(_shadow(), frame)
        assert result["probability"].iloc[0] == 1.0
        assert np.isnan(result["probability"].iloc[1])
        assert np.isnan(result["n_episodes"].iloc[1])

    def test_nan_for_every_row_when_a_required_column_is_entirely_absent(self):
        frame = pd.DataFrame({"a": [1.0, -1.0]})  # "b" missing entirely
        result = score_feature_frame(_shadow(), frame)
        assert result["probability"].isna().all()
        assert result["n_episodes"].isna().all()

    def test_preserves_the_input_index(self):
        frame = pd.DataFrame(
            {"a": [1.0, -1.0], "b": [0.1, 0.2]},
            index=pd.DatetimeIndex(["2026-01-01", "2026-01-02"], tz="UTC"),
        )
        result = score_feature_frame(_shadow(), frame)
        assert list(result.index) == list(frame.index)

    def test_n_episodes_is_nan_for_a_model_family_with_no_such_concept(self):
        shadow = ShadowModel(
            model=_FakeModelNoEpisodes(), feature_columns=["a", "b"], instrument="XAUUSD",
            trained_through="2026-11-01", k=25,
        )
        frame = pd.DataFrame({"a": [1.0, -1.0], "b": [0.1, 0.2]})
        result = score_feature_frame(shadow, frame)
        assert list(result["probability"]) == [1.0, 0.0]
        assert result["n_episodes"].isna().all()


class TestScoreByTimestamp:
    def test_builds_one_shadow_score_per_fully_scored_row(self):
        frame = pd.DataFrame(
            {"a": [1.0, np.nan, -1.0], "b": [0.1, 0.2, 0.3]},
            index=pd.DatetimeIndex(["2026-01-01", "2026-01-02", "2026-01-03"], tz="UTC"),
        )
        scores = score_by_timestamp(_shadow(), frame)

        assert set(scores) == {frame.index[0], frame.index[2]}  # row 1 (NaN "a") excluded
        assert scores[frame.index[0]].confidence == Decimal("1.0000")
        assert scores[frame.index[0]].n_episodes == 7
        assert scores[frame.index[2]].confidence == Decimal("0.0000")

    def test_n_episodes_is_none_not_nan_for_a_model_with_no_such_concept(self):
        shadow = ShadowModel(
            model=_FakeModelNoEpisodes(), feature_columns=["a", "b"], instrument="XAUUSD",
            trained_through="2026-11-01", k=25,
        )
        frame = pd.DataFrame(
            {"a": [1.0], "b": [0.1]}, index=pd.DatetimeIndex(["2026-01-01"], tz="UTC"),
        )
        scores = score_by_timestamp(shadow, frame)
        assert scores[frame.index[0]].n_episodes is None


class TestLoadShadowModel:
    def test_returns_none_when_no_model_file_exists(self):
        load_shadow_model.cache_clear()
        assert load_shadow_model("NOT_A_REAL_INSTRUMENT") is None

    def test_result_is_cached_across_calls(self, monkeypatch, tmp_path):
        import pulse.ml.shadow as shadow_module

        monkeypatch.setattr(shadow_module, "MODELS_DIR", tmp_path)
        load_shadow_model.cache_clear()

        calls = []
        real_joblib_load = shadow_module.joblib.load

        def counting_load(path):
            calls.append(path)
            return real_joblib_load(path)

        import joblib

        model_path = tmp_path / "xauusd_similar_situations_knn.joblib"
        joblib.dump(
            {
                "model": _FakeModel(), "feature_columns": ["a"], "instrument": "XAUUSD",
                "trained_through": "2026-11-01", "k": 25,
            },
            model_path,
        )
        monkeypatch.setattr(shadow_module.joblib, "load", counting_load)

        first = load_shadow_model("XAUUSD")
        second = load_shadow_model("XAUUSD")

        assert first is second
        assert len(calls) == 1
        load_shadow_model.cache_clear()


@pytest.fixture(autouse=True)
def _reset_cache():
    yield
    load_shadow_model.cache_clear()
