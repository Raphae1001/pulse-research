"""The model registry: `pulse.db.models.MLModel`. Every fitted model
VERSION is recorded here, always starting in `status="shadow"` -- scored
against live paper candidates (`score_shadow_candidate`) without ever
influencing a signal's own BUY/SELL/REJECT decision, exactly like
`pulse.ml.candidates`/`labels` never gate on the Risk Engine's sequential
state.

Promotion (a 6-criterion bar) is deliberately NOT automatic --
`promote_model` is the only path from "shadow" to "promoted", and it
refuses outright (naming every criterion that failed, not just the
first) unless all six are met:
  1. >= 300 out-of-sample signals.
  2. Net expectancy positive with its own 95% CI excluding zero.
  3. Brier and log loss not worse than the supplied baseline.
  4. Improvement in >= 2 of the regimes checked (2 out of 3 intended --
     which 3 regimes isn't pinned down anywhere else yet, so the
     caller supplies whichever regime split it actually measured;
     this only enforces the ">= 2" part).
  5. >= 4 weeks of shadow mode elapsed since `shadow_started_at`.
  6. The CI in (2) must already be computed at a multiple-testing-
     corrected confidence level (not a bare 95%) -- this module trusts
     the caller's own corrected CI rather than re-deriving it, since
     the correction depends on the full trial count, which lives in
     `pulse.strategy.registry`, not here.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from pulse.db.models import MLModel
from pulse.timeutil import utcnow

MIN_OOS_SIGNALS = 300
MIN_SHADOW_WEEKS = 4
MIN_IMPROVED_REGIMES = 2


class PromotionDenied(Exception):
    def __init__(self, failures: list[str]) -> None:
        self.failures = failures
        super().__init__("promotion denied: " + "; ".join(failures))


@dataclass(frozen=True)
class PromotionCriteria:
    n_oos_signals: int
    expectancy_r_net: float
    ci_95_lower_multiple_testing_corrected: float
    brier_score: float
    baseline_brier_score: float
    log_loss: float
    baseline_log_loss: float
    regime_improved: dict[str, bool]
    shadow_started_at: datetime
    now: datetime = field(default_factory=utcnow)


def register_model(
    session: Session,
    *,
    instrument: str,
    model_family: str,
    version: str,
    feature_names: list[str],
    train_start: date,
    train_end: date,
    threshold: Decimal,
    validation_metrics: dict,
    artifact_path: str | None = None,
    rollback_of_id: int | None = None,
) -> MLModel:
    """Always creates a `status="shadow"` row -- there is no way to
    create a model already promoted. `rollback_of_id` names the model
    (if any) this version is meant to supersede, so a later
    `rollback_model` has something to restore."""
    model = MLModel(
        instrument=instrument, model_family=model_family, version=version,
        feature_names=feature_names, train_start=train_start, train_end=train_end,
        threshold=threshold, validation_metrics=validation_metrics, test_metrics=None,
        shadow_metrics=None, status="shadow", shadow_started_at=utcnow(),
        promoted_at=None, retired_at=None, rollback_of_id=rollback_of_id,
        artifact_path=artifact_path, created_at=utcnow(),
    )
    session.add(model)
    session.flush()
    return model


def get_model(session: Session, model_id: int) -> MLModel | None:
    return session.get(MLModel, model_id)


def list_models(
    session: Session, *, instrument: str | None = None, status: str | None = None
) -> list[MLModel]:
    stmt = select(MLModel)
    if instrument is not None:
        stmt = stmt.where(MLModel.instrument == instrument)
    if status is not None:
        stmt = stmt.where(MLModel.status == status)
    return list(session.scalars(stmt.order_by(MLModel.created_at)))


def _check_promotion_criteria(criteria: PromotionCriteria) -> list[str]:
    failures = []
    if criteria.n_oos_signals < MIN_OOS_SIGNALS:
        failures.append(
            f"only {criteria.n_oos_signals} out-of-sample signal(s), need >= {MIN_OOS_SIGNALS}"
        )
    if not (criteria.expectancy_r_net > 0 and criteria.ci_95_lower_multiple_testing_corrected > 0):
        failures.append(
            f"net expectancy {criteria.expectancy_r_net:+.4f}R, corrected CI lower bound "
            f"{criteria.ci_95_lower_multiple_testing_corrected:+.4f} -- must be positive"
        )
    if criteria.brier_score > criteria.baseline_brier_score:
        failures.append(
            f"Brier score {criteria.brier_score:.4f} worse than baseline "
            f"{criteria.baseline_brier_score:.4f}"
        )
    if criteria.log_loss > criteria.baseline_log_loss:
        failures.append(
            f"log loss {criteria.log_loss:.4f} worse than baseline {criteria.baseline_log_loss:.4f}"
        )
    n_improved = sum(1 for improved in criteria.regime_improved.values() if improved)
    if n_improved < MIN_IMPROVED_REGIMES:
        failures.append(
            f"improved in only {n_improved}/{len(criteria.regime_improved)} regime(s), "
            f"need >= {MIN_IMPROVED_REGIMES}"
        )
    shadow_weeks = (criteria.now - criteria.shadow_started_at) / timedelta(weeks=1)
    if shadow_weeks < MIN_SHADOW_WEEKS:
        failures.append(
            f"only {shadow_weeks:.1f} week(s) of shadow mode, need >= {MIN_SHADOW_WEEKS}"
        )
    return failures


def promote_model(
    session: Session, model_id: int, *, criteria: PromotionCriteria, test_metrics: dict
) -> MLModel:
    """Raises `PromotionDenied` (every failed criterion, not just the
    first) unless all six conditions are met. Retires
    every other currently-promoted model for the same instrument --
    one promoted model per instrument at a time, same discipline as
    the Risk Engine's "one position at a time".
    """
    model = get_model(session, model_id)
    if model is None:
        raise ValueError(f"no MLModel with id={model_id}")
    if model.status != "shadow":
        raise ValueError(f"model {model_id} is {model.status!r}, not eligible from shadow")

    failures = _check_promotion_criteria(criteria)
    if failures:
        raise PromotionDenied(failures)

    now = utcnow()
    for other in list_models(session, instrument=model.instrument, status="promoted"):
        other.status = "retired"
        other.retired_at = now

    model.status = "promoted"
    model.promoted_at = now
    model.test_metrics = test_metrics
    session.flush()
    return model


def rollback_model(session: Session, model_id: int) -> MLModel:
    """Retires a promoted model and restores whichever model it replaced
    (`rollback_of_id`), if any. Never deletes a row: a retired model stays
    in the registry as history.
    """
    model = get_model(session, model_id)
    if model is None:
        raise ValueError(f"no MLModel with id={model_id}")
    if model.status != "promoted":
        raise ValueError(f"model {model_id} is {model.status!r}, not currently promoted")

    now = utcnow()
    model.status = "retired"
    model.retired_at = now

    if model.rollback_of_id is not None:
        restored = get_model(session, model.rollback_of_id)
        if restored is not None:
            restored.status = "promoted"
            restored.promoted_at = now
    session.flush()
    return model


def score_shadow_candidate(predicted_proba: float) -> Decimal:
    """What the live engine stores on a paper `TradeRecord.ml_confidence`
    for a model still in shadow mode -- a plain pass-through, named so
    every shadow-mode call site reads the same way and so it is
    trivially greppable apart from a model actually gating a signal
    (which never happens: shadow predictions are recorded, never
    consulted by the Risk Engine)."""
    return Decimal(str(round(predicted_proba, 4)))
