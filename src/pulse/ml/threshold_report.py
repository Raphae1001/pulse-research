"""Per-confidence-threshold report. For every threshold in
`DEFAULT_THRESHOLDS`, using each VALIDATION candidate's own
out-of-fold prediction (`pulse.ml.validation.oof_predictions_walk_forward`
-- never an in-sample one), reports: how many candidates the model
would actually have alerted on (predicted P(hit_tp) >= threshold), the
fraction that hit TP, net expectancy in R and in ILS, a 95% bootstrap
CI, stability by year and by trend/range regime, and the model's top
10 most important features.

States plainly whether ANY threshold clears the bar for "worth testing
on the holdout at all": net expectancy > 0, the 95% CI's lower bound
> 0, win rate >= 45%, and >= 100 trades -- all computed on the
VALIDATION OOF predictions. This is NOT the holdout test and NOT the
stricter promotion bar (`pulse.ml.registry`): it only answers "is there
a threshold worth taking to the one-shot holdout test".
"""

from dataclasses import dataclass, field

import numpy as np

from pulse.ml.labels import LabeledCandidate
from pulse.strategy.backtest import Regime, bootstrap_ci

DEFAULT_THRESHOLDS = (0.5, 0.6, 0.7, 0.8, 0.9)
MIN_WIN_RATE = 0.45
MIN_TRADES = 100
RNG_SEED = 20261115  # fixed, never re-rolled -- same discipline as elsewhere (pulse.strategy.cli)


@dataclass(frozen=True)
class GroupResult:
    trade_count: int
    win_rate: float
    expectancy_r_net: float
    expectancy_ils_net: float


@dataclass(frozen=True)
class ThresholdResult:
    threshold: float
    trade_count: int
    win_rate: float
    expectancy_r_net: float
    expectancy_ils_net: float
    bootstrap_ci_95_r_net: tuple[float, float]
    by_year: dict[int, GroupResult] = field(default_factory=dict)
    by_regime: dict[Regime, GroupResult] = field(default_factory=dict)
    clears_the_bar: bool = False


@dataclass(frozen=True)
class ThresholdReport:
    results: list[ThresholdResult]
    top_features: list[tuple[str, float]]
    any_threshold_clears_the_bar: bool


def _group_result(hit_tp: np.ndarray, r_net: np.ndarray, ils_net: np.ndarray) -> GroupResult:
    if len(hit_tp) == 0:
        return GroupResult(
            trade_count=0, win_rate=0.0, expectancy_r_net=0.0, expectancy_ils_net=0.0
        )
    return GroupResult(
        trade_count=len(hit_tp),
        win_rate=float(hit_tp.mean()),
        expectancy_r_net=float(r_net.mean()),
        expectancy_ils_net=float(ils_net.mean()),
    )


def _clears_the_bar(
    *,
    trade_count: int,
    win_rate: float,
    expectancy_r_net: float,
    ci: tuple[float, float],
    by_year: dict[int, GroupResult],
    min_trades: int,
    min_win_rate: float,
    min_fraction_years_positive: float | None,
) -> bool:
    ci_low, _ = ci
    base = (
        trade_count >= min_trades
        and win_rate >= min_win_rate
        and expectancy_r_net > 0
        and not np.isnan(ci_low)
        and ci_low > 0
    )
    if not base or min_fraction_years_positive is None:
        return base
    years_with_trades = [g for g in by_year.values() if g.trade_count > 0]
    if not years_with_trades:
        return False
    fraction_positive = sum(g.expectancy_r_net > 0 for g in years_with_trades) / len(
        years_with_trades
    )
    return fraction_positive >= min_fraction_years_positive


def build_threshold_report(
    candidates: list[LabeledCandidate],
    oof_proba: np.ndarray,
    *,
    regimes: list[Regime],
    thresholds: tuple[float, ...] = DEFAULT_THRESHOLDS,
    rng_seed: int = RNG_SEED,
    top_features: list[tuple[str, float]] | None = None,
    min_trades: int = MIN_TRADES,
    min_win_rate: float = MIN_WIN_RATE,
    bootstrap_confidence: float = 0.95,
    min_fraction_years_positive: float | None = None,
) -> ThresholdReport:
    """`oof_proba`/`regimes` must be row-aligned with `candidates` (same
    convention as `pulse.ml.validation`). Candidates with a `NaN`
    OOF prediction (never tested -- the warm-up segment, or a skipped
    fold) are excluded from every threshold, never counted as a miss.

    `min_trades`/`min_win_rate`/`bootstrap_confidence`/
    `min_fraction_years_positive` default to the bar used for
    `docs/xauusd_threshold_report.md` (>=100 trades, >=45% win rate, a
    bare 95% CI, no year-stability check). The stricter,
    Bonferroni-corrected bar of `docs/f_protocol.md` overrides all four
    explicitly -- never a silent change to what was already reported.
    """
    if len(oof_proba) != len(candidates) or len(regimes) != len(candidates):
        raise ValueError("oof_proba and regimes must be row-aligned with candidates")

    tested = ~np.isnan(oof_proba)
    hit_tp = np.array([float(c.hit_tp) for c in candidates])[tested]
    r_net = np.array([c.r_multiple_net for c in candidates])[tested]
    ils_net = np.array([c.r_multiple_net * c.risk_ils for c in candidates])[tested]
    years = np.array([c.execution_ts.year for c in candidates])[tested]
    regime_arr = np.array(regimes, dtype=object)[tested]
    proba = oof_proba[tested]

    results = []
    for threshold in thresholds:
        selected = proba >= threshold
        r_sel = r_net[selected]
        ils_sel = ils_net[selected]
        hit_sel = hit_tp[selected]
        years_sel = years[selected]
        regime_sel = regime_arr[selected]

        by_year = {
            int(year): _group_result(hit_sel[years_sel == year], r_sel[years_sel == year],
                                      ils_sel[years_sel == year])
            for year in sorted(set(years_sel))
        }
        by_regime = {
            regime: _group_result(hit_sel[regime_sel == regime], r_sel[regime_sel == regime],
                                   ils_sel[regime_sel == regime])
            for regime in sorted(set(regime_sel))
        }

        base = _group_result(hit_sel, r_sel, ils_sel)
        ci = bootstrap_ci(list(r_sel), rng_seed, confidence=bootstrap_confidence)
        results.append(
            ThresholdResult(
                threshold=threshold, trade_count=base.trade_count, win_rate=base.win_rate,
                expectancy_r_net=base.expectancy_r_net, expectancy_ils_net=base.expectancy_ils_net,
                bootstrap_ci_95_r_net=ci, by_year=by_year, by_regime=by_regime,
                clears_the_bar=_clears_the_bar(
                    trade_count=base.trade_count, win_rate=base.win_rate,
                    expectancy_r_net=base.expectancy_r_net, ci=ci, by_year=by_year,
                    min_trades=min_trades, min_win_rate=min_win_rate,
                    min_fraction_years_positive=min_fraction_years_positive,
                ),
            )
        )

    return ThresholdReport(
        results=results,
        top_features=top_features or [],
        any_threshold_clears_the_bar=any(r.clears_the_bar for r in results),
    )


def lightgbm_feature_importances(
    model, feature_names: list[str], *, top_n: int = 10
) -> list[tuple[str, float]]:
    """Averages `feature_importances_` across every CV fold's internal
    base estimator inside a `CalibratedClassifierCV`-wrapped LightGBM
    model (`pulse.ml.models.build_lightgbm_model`) -- there is no
    single fitted estimator to read it from directly once calibrated.
    """
    importances = np.mean(
        [cc.estimator.feature_importances_ for cc in model.calibrated_classifiers_], axis=0
    )
    ranked = sorted(zip(feature_names, importances, strict=True), key=lambda p: -p[1])
    return [(name, float(value)) for name, value in ranked[:top_n]]
