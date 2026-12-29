"""Fits the current best shadow model (KNN "similar situations", k=25
-- the least-bad result of the validation sweep, see
docs/xauusd_threshold_report.md) on all available history
through today, and saves it for the live engine to load and score new
paper candidates with (`pulse.ml.shadow`), never to gate them.

Intended to be re-run monthly, never promoting anything by itself: this
script only ever fits and saves a model; promoting one is
`pulse.ml.registry.promote_model`, a deliberate separate act this script
never calls.

    uv run python scripts/train_shadow_model.py --instrument XAUUSD
"""

import argparse
import logging
from datetime import date
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from pulse.broker_config import load_broker_config
from pulse.db.session import get_sessionmaker
from pulse.ml.models import SimilarSituationsModel
from pulse.ml.pipeline import build_training_dataset
from pulse.risk.limits import RiskLimits
from pulse.strategy.costs import CostModel
from pulse.timeutil import utcnow

log = logging.getLogger("pulse.train_shadow_model")

K_NEIGHBORS = 25
MODELS_DIR = Path(__file__).resolve().parents[1] / "models"


def train(instrument: str, start: date) -> Path:
    broker_config = load_broker_config()
    cost_model = CostModel.from_broker_config(broker_config)
    risk_limits = RiskLimits()

    today = utcnow().date()
    with get_sessionmaker()() as session:
        labeled, features = build_training_dataset(
            session, instrument, start, today,
            broker_config=broker_config, cost_model=cost_model, risk_limits=risk_limits,
        )
    log.info(
        "%s: %d labeled candidates, %d feature columns",
        instrument, len(labeled), features.shape[1],
    )
    if len(labeled) < K_NEIGHBORS:
        raise SystemExit(f"only {len(labeled)} candidates -- not enough to fit k={K_NEIGHBORS}")

    y = np.array([float(c.hit_tp) for c in labeled])
    ts = pd.DatetimeIndex([c.execution_ts for c in labeled])
    model = SimilarSituationsModel(k=K_NEIGHBORS).fit(features.to_numpy(), y, ts)

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = MODELS_DIR / f"{instrument.lower()}_similar_situations_knn.joblib"
    joblib.dump(
        {
            "model": model,
            "feature_columns": list(features.columns),
            "instrument": instrument,
            "trained_through": today.isoformat(),
            "k": K_NEIGHBORS,
        },
        out_path,
    )
    log.info("saved shadow model to %s", out_path)
    return out_path


def main() -> None:
    logging.basicConfig(level="INFO", format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--instrument", required=True)
    parser.add_argument(
        "--start", type=lambda s: date.fromisoformat(s), default=date(2023, 1, 1),
        help="Training window start (default 2023-01-01 -- the complete, already-imported range)",
    )
    args = parser.parse_args()
    train(args.instrument, args.start)


if __name__ == "__main__":
    main()
