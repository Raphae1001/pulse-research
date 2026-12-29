"""Trial registry.

Every backtest run is recorded here -- selection happens on
`validation_metrics`, and the final measurement on a held-out test
period that was never used for selection, never the other way round.
`count_trials` is what a report uses to correct for how many
configurations were tried, so `data_source="synthetic"` (engine
validation, no performance conclusion) is kept separate from
`data_source="real"` by construction: a caller only ever counts the
kind of trial relevant to the claim being corrected.
"""

from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pulse.db.models import Trial
from pulse.timeutil import utcnow

TRIAL_SOURCE_VERSION = "trial_registry_v1"


def record_trial(
    session: Session,
    *,
    instrument: str,
    strategy: str,
    params: dict[str, Any],
    cost_params: dict[str, Any],
    data_source: str,
    train_start: date,
    train_end: date,
    validation_start: date,
    validation_end: date,
    test_start: date,
    test_end: date,
    rng_seed: int,
    validation_metrics: dict[str, Any],
    test_metrics: dict[str, Any] | None = None,
) -> Trial:
    trial = Trial(
        instrument=instrument,
        strategy=strategy,
        params=params,
        cost_params=cost_params,
        data_source=data_source,
        train_start=train_start,
        train_end=train_end,
        validation_start=validation_start,
        validation_end=validation_end,
        test_start=test_start,
        test_end=test_end,
        rng_seed=rng_seed,
        source_version=TRIAL_SOURCE_VERSION,
        validation_metrics=validation_metrics,
        test_metrics=test_metrics,
        created_at=utcnow(),
    )
    session.add(trial)
    session.flush()
    return trial


def count_trials(
    session: Session,
    *,
    instrument: str | None = None,
    strategy: str | None = None,
    data_source: str | None = None,
) -> int:
    stmt = select(func.count()).select_from(Trial)
    if instrument is not None:
        stmt = stmt.where(Trial.instrument == instrument)
    if strategy is not None:
        stmt = stmt.where(Trial.strategy == strategy)
    if data_source is not None:
        stmt = stmt.where(Trial.data_source == data_source)
    return session.scalar(stmt) or 0
