from decimal import Decimal

import pytest

from pulse.risk.limits import MIN_HOLD_FLOOR_MINUTES, RiskLimits


def test_min_hold_minutes_cannot_go_below_the_hard_floor():
    with pytest.raises(ValueError, match="floor"):
        RiskLimits(min_hold_minutes=MIN_HOLD_FLOOR_MINUTES - 1)


def test_min_hold_minutes_at_the_floor_is_allowed():
    limits = RiskLimits(min_hold_minutes=MIN_HOLD_FLOOR_MINUTES)
    assert limits.min_hold_minutes == MIN_HOLD_FLOOR_MINUTES


def test_stop_pct_of_margin_must_be_positive():
    with pytest.raises(ValueError, match="stop_pct_of_margin"):
        RiskLimits(stop_pct_of_margin=Decimal("0"))


def test_take_profit_r_must_be_positive():
    with pytest.raises(ValueError, match="take_profit_r"):
        RiskLimits(take_profit_r=Decimal("-1"))


def test_max_stops_per_day_must_be_at_least_one():
    with pytest.raises(ValueError, match="max_stops_per_day"):
        RiskLimits(max_stops_per_day=0)


def test_daily_loss_pause_ils_must_be_positive():
    with pytest.raises(ValueError, match="daily_loss_pause_ils"):
        RiskLimits(daily_loss_pause_ils=Decimal("0"))


def test_defaults():
    limits = RiskLimits()
    assert limits.stop_pct_of_margin == Decimal("0.30")
    assert limits.take_profit_r == Decimal("1.67")
    assert limits.max_stops_per_day == 2
    assert limits.daily_loss_pause_ils == Decimal("200")
