"""Performance page: paper (live, mode="paper") results compared
against the reference backtest number the shadow model was actually
selected on (the validation report for similar_situations_knn, k=25,
threshold=0.7), plus the consumed holdout shown purely for information
(never again a selection/promotion input). Trade count is tracked
against the 300-trade bar the pre-registered protocol
(docs/f_protocol.md) requires before any expectancy claim is taken
seriously.

The reference numbers below are copied from docs/xauusd_threshold_report.md
(validation) and docs/xauusd_holdout_d8_report.md (holdout) -- real
numbers from real runs, not placeholders. They only need to change if
a *different* model/threshold is ever promoted to shadow.
"""

from collections import defaultdict
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from pulse.auth.dependencies import get_current_user
from pulse.db.models import SignalState, TradeRecord
from pulse.db.session import get_session
from pulse.ml.registry import list_models
from pulse.strategy.backtest import bootstrap_ci

router = APIRouter(
    prefix="/performance", tags=["performance"], dependencies=[Depends(get_current_user)]
)

MIN_TRADES_TARGET = 300
BOOTSTRAP_RNG_SEED = 20261118

REFERENCE_MODEL_LABEL = "similar_situations_knn (k=25, seuil=0.7)"


@dataclass(frozen=True)
class _StaticReference:
    period_label: str
    n_trades: int
    win_rate_pct: float
    expectancy_r: float
    ci95_r: tuple[float, float]
    note: str


# The number the model/threshold was actually chosen on,
# BEFORE the holdout was ever touched (docs/xauusd_threshold_report.md,
# similar_situations_knn table, seuil=0.7 row).
REFERENCE_VALIDATION = _StaticReference(
    period_label="2023-01-01 -> 2026-02-14 (validation)",
    n_trades=3395,
    win_rate_pct=20.4,
    expectancy_r=-0.1454,
    ci95_r=(-0.1759, -0.1149),
    note="Resultat sur lequel le modele/seuil a ete choisi, avant tout acces au holdout.",
)

# The holdout's 3rd and FINAL use. Informational only: it never again
# feeds a selection/promotion decision, so it is shown here but excluded
# from every comparison/CI computed against the live paper results below.
REFERENCE_HOLDOUT = _StaticReference(
    period_label="2026-02-17 -> 2026-11-17 (holdout, CONSOMME)",
    n_trades=488,
    win_rate_pct=30.5,
    expectancy_r=-0.0464,
    ci95_r=(-0.134, 0.044),
    note=(
        "Holdout deja consomme (3e et derniere utilisation). Affiche a titre "
        "informatif uniquement -- ne sert plus a aucune decision de selection "
        "ou de promotion."
    ),
)


class StaticReferenceOut(BaseModel):
    period_label: str
    n_trades: int
    win_rate_pct: float
    expectancy_r: float
    ci95_r: tuple[float, float]
    note: str


class WeeklyPaperResultOut(BaseModel):
    week_start: str
    n_trades: int
    win_rate_pct: float
    expectancy_r: float


class PaperLiveSummaryOut(BaseModel):
    n_trades_closed: int
    n_trades_target: int
    win_rate_pct: float | None
    expectancy_r: float | None
    ci95_r: tuple[float, float] | None
    weekly: list[WeeklyPaperResultOut]


class PerformanceSummaryOut(BaseModel):
    paper_banner: str
    model_promoted: bool
    reference_model_label: str
    reference_validation: StaticReferenceOut
    reference_holdout: StaticReferenceOut
    paper_live: PaperLiveSummaryOut


def _static_reference_out(ref: _StaticReference) -> StaticReferenceOut:
    return StaticReferenceOut(
        period_label=ref.period_label,
        n_trades=ref.n_trades,
        win_rate_pct=ref.win_rate_pct,
        expectancy_r=ref.expectancy_r,
        ci95_r=ref.ci95_r,
        note=ref.note,
    )


def _week_start_label(ts) -> str:
    iso_year, iso_week, _ = ts.isocalendar()
    return f"{iso_year}-S{iso_week:02d}"


def _paper_live_summary(session: Session) -> PaperLiveSummaryOut:
    # BUY/SELL only -- a REJECT row is tracked to its outcome too, for
    # learning purposes, but it was never actually recommended, so it must
    # never count towards what PULSE's live performance claims to be.
    rows = session.scalars(
        select(TradeRecord).where(
            TradeRecord.mode == "paper",
            TradeRecord.status == "closed",
            TradeRecord.r_multiple_gross.is_not(None),
            TradeRecord.signal_state.in_(SignalState.TAKEN),
        )
    ).all()

    n_trades = len(rows)
    if n_trades == 0:
        return PaperLiveSummaryOut(
            n_trades_closed=0,
            n_trades_target=MIN_TRADES_TARGET,
            win_rate_pct=None,
            expectancy_r=None,
            ci95_r=None,
            weekly=[],
        )

    r_values = [float(row.r_multiple_gross) for row in rows]
    wins = sum(1 for row in rows if row.outcome == "tp")
    win_rate_pct = round(100.0 * wins / n_trades, 1)
    expectancy_r = round(sum(r_values) / n_trades, 4)
    ci = bootstrap_ci(r_values, BOOTSTRAP_RNG_SEED)

    by_week: dict[str, list[tuple[float, bool]]] = defaultdict(list)
    for row in rows:
        anchor = row.exit_ts or row.ts
        is_win = row.outcome == "tp"
        by_week[_week_start_label(anchor)].append((float(row.r_multiple_gross), is_win))

    weekly = [
        WeeklyPaperResultOut(
            week_start=week,
            n_trades=len(entries),
            win_rate_pct=round(100.0 * sum(1 for _, win in entries if win) / len(entries), 1),
            expectancy_r=round(sum(r for r, _ in entries) / len(entries), 4),
        )
        for week, entries in sorted(by_week.items())
    ]

    return PaperLiveSummaryOut(
        n_trades_closed=n_trades,
        n_trades_target=MIN_TRADES_TARGET,
        win_rate_pct=win_rate_pct,
        expectancy_r=expectancy_r,
        ci95_r=(round(ci[0], 4), round(ci[1], 4)),
        weekly=weekly,
    )


@router.get("/summary", response_model=PerformanceSummaryOut)
def performance_summary(
    session: Annotated[Session, Depends(get_session)],
) -> PerformanceSummaryOut:
    promoted = list_models(session, status="promoted")
    return PerformanceSummaryOut(
        paper_banner="PAPER -- modele non valide",
        model_promoted=len(promoted) > 0,
        reference_model_label=REFERENCE_MODEL_LABEL,
        reference_validation=_static_reference_out(REFERENCE_VALIDATION),
        reference_holdout=_static_reference_out(REFERENCE_HOLDOUT),
        paper_live=_paper_live_summary(session),
    )
