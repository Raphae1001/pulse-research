from datetime import date, timedelta
from decimal import Decimal

import pytest

from pulse.ml.registry import (
    MIN_IMPROVED_REGIMES,
    MIN_OOS_SIGNALS,
    MIN_SHADOW_WEEKS,
    PromotionCriteria,
    PromotionDenied,
    get_model,
    list_models,
    promote_model,
    register_model,
    rollback_model,
    score_shadow_candidate,
)
from pulse.timeutil import utcnow

INSTRUMENT = "XAUUSD"


def _register(session, **overrides):
    defaults = dict(
        instrument=INSTRUMENT, model_family="lightgbm_calibrated", version="v1",
        feature_names=["ctx_atr", "cdl_doji"], train_start=date(2023, 1, 1),
        train_end=date(2026, 2, 10), threshold=Decimal("0.7"),
        validation_metrics={"trade_count": 150, "win_rate": 0.5},
    )
    defaults.update(overrides)
    return register_model(session, **defaults)


def _passing_criteria(**overrides) -> PromotionCriteria:
    defaults = dict(
        n_oos_signals=350,
        expectancy_r_net=0.1,
        ci_95_lower_multiple_testing_corrected=0.02,
        brier_score=0.20,
        baseline_brier_score=0.25,
        log_loss=0.60,
        baseline_log_loss=0.65,
        regime_improved={"trend": True, "range": True},
        shadow_started_at=utcnow() - timedelta(weeks=5),
    )
    defaults.update(overrides)
    return PromotionCriteria(**defaults)


class TestRegisterModel:
    def test_registers_in_shadow_status_with_a_shadow_start_time(self, session):
        model = _register(session)
        assert model.status == "shadow"
        assert model.shadow_started_at is not None
        assert model.promoted_at is None
        assert model.id is not None

    def test_list_models_filters_by_instrument_and_status(self, session):
        _register(session, version="v1")
        _register(session, version="v2", instrument="NSXUSD")

        assert len(list_models(session, instrument=INSTRUMENT)) == 1
        assert len(list_models(session, status="shadow")) == 2
        assert len(list_models(session, instrument="NSXUSD")) == 1

    def test_get_model_returns_none_for_unknown_id(self, session):
        assert get_model(session, 999999) is None


class TestPromoteModel:
    def test_promotes_when_every_criterion_passes(self, session):
        model = _register(session)
        promoted = promote_model(
            session, model.id, criteria=_passing_criteria(), test_metrics={"trade_count": 350}
        )
        assert promoted.status == "promoted"
        assert promoted.promoted_at is not None
        assert promoted.test_metrics == {"trade_count": 350}

    def test_denies_and_names_every_failed_criterion_not_just_the_first(self, session):
        model = _register(session)
        bad_criteria = _passing_criteria(
            n_oos_signals=10, expectancy_r_net=-0.1, shadow_started_at=utcnow(),
        )
        with pytest.raises(PromotionDenied) as exc_info:
            promote_model(session, model.id, criteria=bad_criteria, test_metrics={})

        failures = exc_info.value.failures
        assert len(failures) == 3  # signals, expectancy, shadow weeks all failed
        assert any("out-of-sample" in f for f in failures)
        assert any("expectancy" in f for f in failures)
        assert any("shadow mode" in f for f in failures)

    def test_denies_on_a_negative_ci_lower_bound_even_with_positive_expectancy(self, session):
        model = _register(session)
        criteria = _passing_criteria(
            expectancy_r_net=0.05, ci_95_lower_multiple_testing_corrected=-0.01
        )
        with pytest.raises(PromotionDenied):
            promote_model(session, model.id, criteria=criteria, test_metrics={})

    def test_denies_on_a_degraded_brier_score(self, session):
        model = _register(session)
        criteria = _passing_criteria(brier_score=0.30, baseline_brier_score=0.25)
        with pytest.raises(PromotionDenied) as exc_info:
            promote_model(session, model.id, criteria=criteria, test_metrics={})
        assert any("Brier" in f for f in exc_info.value.failures)

    def test_denies_with_fewer_than_the_minimum_improved_regimes(self, session):
        model = _register(session)
        criteria = _passing_criteria(regime_improved={"trend": True, "range": False})
        with pytest.raises(PromotionDenied) as exc_info:
            promote_model(session, model.id, criteria=criteria, test_metrics={})
        assert any("regime" in f for f in exc_info.value.failures)

    def test_refuses_to_promote_a_model_not_in_shadow_status(self, session):
        model = _register(session)
        promote_model(session, model.id, criteria=_passing_criteria(), test_metrics={})
        with pytest.raises(ValueError, match="not eligible from shadow"):
            promote_model(session, model.id, criteria=_passing_criteria(), test_metrics={})

    def test_promoting_a_second_model_retires_the_first_for_the_same_instrument(self, session):
        first = _register(session, version="v1")
        promote_model(session, first.id, criteria=_passing_criteria(), test_metrics={})

        second = _register(session, version="v2")
        promote_model(session, second.id, criteria=_passing_criteria(), test_metrics={})

        session.refresh(first)
        assert first.status == "retired"
        assert first.retired_at is not None
        assert get_model(session, second.id).status == "promoted"

    def test_promotion_criteria_constants(self):
        assert MIN_OOS_SIGNALS == 300
        assert MIN_SHADOW_WEEKS == 4
        assert MIN_IMPROVED_REGIMES == 2


class TestRollbackModel:
    def test_retires_a_promoted_model_and_restores_its_predecessor(self, session):
        first = _register(session, version="v1")
        promote_model(session, first.id, criteria=_passing_criteria(), test_metrics={})

        second = _register(session, version="v2", rollback_of_id=first.id)
        second.status = "promoted"  # simulate a second promotion already having happened
        session.flush()

        rolled_back = rollback_model(session, second.id)
        assert rolled_back.status == "retired"
        session.refresh(first)
        assert first.status == "promoted"

    def test_rolling_back_a_model_with_no_predecessor_just_retires_it(self, session):
        model = _register(session)
        promote_model(session, model.id, criteria=_passing_criteria(), test_metrics={})

        rolled_back = rollback_model(session, model.id)
        assert rolled_back.status == "retired"

    def test_refuses_to_roll_back_a_model_that_is_not_promoted(self, session):
        model = _register(session)
        with pytest.raises(ValueError, match="not currently promoted"):
            rollback_model(session, model.id)


def test_score_shadow_candidate_rounds_to_four_decimal_places():
    assert score_shadow_candidate(0.123456) == Decimal("0.1235")
