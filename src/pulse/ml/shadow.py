"""Shadow mode: loads a model persisted by `scripts/train_shadow_model.py`
and scores live candidates with it. This is the ONLY thing
`TradeRecord.ml_confidence` is for -- recorded for display and for
comparing against realized outcomes once enough data accumulates, never
promoted automatically. Nothing here is ever consulted by the Risk Engine
or by `pulse.live.engine`'s own BUY/SELL/REJECT decision.
"""

import logging
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from pulse.ml.registry import score_shadow_candidate

log = logging.getLogger("pulse.ml.shadow")

MODELS_DIR = Path(__file__).resolve().parents[3] / "models"


@dataclass(frozen=True)
class ShadowModel:
    model: object  # pulse.ml.models.SimilarSituationsModel (or any .predict()-compatible model)
    feature_columns: list[str]
    instrument: str
    trained_through: str
    k: int


@lru_cache(maxsize=8)
def load_shadow_model(instrument: str) -> ShadowModel | None:
    """Cached for the worker process's lifetime -- a monthly retrain
    (`scripts/train_shadow_model.py`) only takes effect after the
    worker restarts and reloads this, same as any other config change.
    Returns None (never raises) when no model has been trained yet for
    this instrument, so live scoring just stays absent rather than
    failing the whole cycle.
    """
    path = MODELS_DIR / f"{instrument.lower()}_similar_situations_knn.joblib"
    if not path.exists():
        log.info(
            "no shadow model found for %s at %s -- ml_confidence stays empty", instrument, path
        )
        return None
    payload = joblib.load(path)
    log.info(
        "loaded shadow model for %s: trained through %s, k=%d, %d feature(s)",
        instrument, payload["trained_through"], payload["k"], len(payload["feature_columns"]),
    )
    return ShadowModel(
        model=payload["model"], feature_columns=payload["feature_columns"],
        instrument=payload["instrument"], trained_through=payload["trained_through"],
        k=payload["k"],
    )


def score_feature_frame(shadow: ShadowModel, feature_frame: pd.DataFrame) -> pd.DataFrame:
    """Predicted P(hit_tp) (`probability`) and, when the model is a
    `SimilarSituationsModel`, its own number of independent episodes
    (`n_episodes` -- `NaN` for a model family with no such concept) for
    every row of `feature_frame`, indexed the same way. Both `NaN` wherever
    a required feature column is missing or NaN for that row (warm-up, or a
    feature absent this period, e.g. `ctx_spread`) -- never a guessed
    score.
    """
    missing = [c for c in shadow.feature_columns if c not in feature_frame.columns]
    aligned = feature_frame.reindex(columns=shadow.feature_columns)
    if missing:
        log.warning(
            "%d feature column(s) missing from the live frame, treated as NaN: %s",
            len(missing), missing,
        )

    result = pd.DataFrame(
        {"probability": np.nan, "n_episodes": np.nan}, index=feature_frame.index
    )
    valid = ~aligned.isna().any(axis=1)
    if valid.any():
        predictions = shadow.model.predict(aligned.loc[valid].to_numpy())
        result.loc[valid, "probability"] = [p.probability for p in predictions]
        result.loc[valid, "n_episodes"] = [
            getattr(p, "n_independent_episodes", np.nan) for p in predictions
        ]
    return result


@dataclass(frozen=True)
class ShadowScore:
    confidence: Decimal
    n_episodes: int | None


def score_by_timestamp(shadow: ShadowModel, feature_frame: pd.DataFrame) -> dict:
    """`score_feature_frame`, reduced to `{ts: ShadowScore}` for every
    row that actually got a score -- what `pulse.live.engine` threads
    through to `TradeRecord.ml_confidence`/`ml_n_episodes`."""
    scored = score_feature_frame(shadow, feature_frame)
    out = {}
    for ts, row in scored.iterrows():
        if pd.isna(row["probability"]):
            continue
        n_episodes = int(row["n_episodes"]) if pd.notna(row["n_episodes"]) else None
        out[ts] = ShadowScore(
            confidence=score_shadow_candidate(row["probability"]), n_episodes=n_episodes
        )
    return out
