from decimal import Decimal

import pytest

from pulse.broker_config import load_broker_config
from pulse.strategy.costs import (
    CostModel,
    apply_costs,
    effective_spread,
    trade_cost,
    usd_to_account_currency,
)

ONE_OZ = Decimal("1")


def test_effective_spread_prefers_observed_over_default():
    model = CostModel(default_spread_usd=Decimal("0.74"))
    assert effective_spread(model, Decimal("0.40")) == Decimal("0.40")
    assert effective_spread(model, None) == Decimal("0.74")


def test_trade_cost_adds_slippage_only_on_a_stop_exit():
    model = CostModel(default_spread_usd=Decimal("0.50"), slippage_usd=Decimal("0.10"))

    stopped = trade_cost(model, position_size_oz=ONE_OZ, exit_was_stopped=True)
    clean = trade_cost(model, position_size_oz=ONE_OZ, exit_was_stopped=False)

    assert stopped.total_usd == Decimal("0.60")
    assert clean.total_usd == Decimal("0.50")


def test_trade_cost_scales_with_position_size():
    model = CostModel(default_spread_usd=Decimal("0.50"), slippage_usd=Decimal("0.10"))

    cost = trade_cost(model, position_size_oz=Decimal("3"), exit_was_stopped=True)

    assert cost.spread_usd == Decimal("1.50")
    assert cost.slippage_usd == Decimal("0.30")


def test_apply_costs_rejects_a_non_positive_stop_distance():
    model = CostModel()
    with pytest.raises(ValueError, match="positive"):
        apply_costs(
            model,
            r_multiple_gross=Decimal("1"),
            stop_distance_usd=Decimal("0"),
            position_size_oz=ONE_OZ,
            exit_was_stopped=False,
        )


def test_apply_costs_rejects_a_non_positive_position_size():
    model = CostModel()
    with pytest.raises(ValueError, match="position_size_oz"):
        apply_costs(
            model,
            r_multiple_gross=Decimal("1"),
            stop_distance_usd=Decimal("5"),
            position_size_oz=Decimal("0"),
            exit_was_stopped=False,
        )


def test_apply_costs_on_a_winning_trade_taxes_only_the_net_profit():
    model = CostModel(
        default_spread_usd=Decimal("0.50"),
        slippage_usd=Decimal("0.10"),
        usd_per_oz_per_usd_move=Decimal("1"),
        tax_rate=Decimal("0.25"),
        usd_to_ils=Decimal("3.70"),
    )

    result = apply_costs(
        model,
        r_multiple_gross=Decimal("2"),  # 2R on a $5 stop, 1oz => $10 gross
        stop_distance_usd=Decimal("5"),
        position_size_oz=ONE_OZ,
        exit_was_stopped=False,  # took profit cleanly, no slippage
        observed_spread=None,
    )

    assert result.gross_usd == Decimal("10")
    assert result.costs.total_usd == Decimal("0.50")  # no slippage: not a stop exit
    assert result.net_before_tax_usd == Decimal("9.50")
    assert result.tax_usd == Decimal("9.50") * Decimal("0.25")
    assert result.net_after_tax_usd == Decimal("9.50") - result.tax_usd
    assert result.net_after_tax_ils == result.net_after_tax_usd * Decimal("3.70")
    assert result.net_r_after_costs == result.net_after_tax_usd / Decimal("5")
    assert result.spread_cost_r == Decimal("0.50") / Decimal("5")


def test_apply_costs_on_a_losing_trade_never_taxes_the_loss():
    model = CostModel(default_spread_usd=Decimal("0.50"), slippage_usd=Decimal("0.10"))

    result = apply_costs(
        model,
        r_multiple_gross=Decimal("-1"),  # a full stop-out on a $5 stop, 1oz => -$5 gross
        stop_distance_usd=Decimal("5"),
        position_size_oz=ONE_OZ,
        exit_was_stopped=True,
    )

    assert result.gross_usd == Decimal("-5")
    assert result.costs.total_usd == Decimal("0.60")  # spread + slippage, stopped out
    assert result.net_before_tax_usd == Decimal("-5.60")
    assert result.tax_usd == Decimal("0")
    assert result.net_after_tax_usd == Decimal("-5.60")


def test_apply_costs_uses_observed_spread_when_given():
    model = CostModel(default_spread_usd=Decimal("0.74"))

    result = apply_costs(
        model,
        r_multiple_gross=Decimal("1"),
        stop_distance_usd=Decimal("5"),
        position_size_oz=ONE_OZ,
        exit_was_stopped=False,
        observed_spread=Decimal("0.30"),
    )

    assert result.costs.spread_usd == Decimal("0.30")


def test_apply_costs_scales_gross_and_costs_with_position_size():
    model = CostModel(default_spread_usd=Decimal("0.50"), usd_per_oz_per_usd_move=Decimal("1"))

    one_oz = apply_costs(
        model,
        r_multiple_gross=Decimal("1"),
        stop_distance_usd=Decimal("5"),
        position_size_oz=Decimal("1"),
        exit_was_stopped=False,
    )
    three_oz = apply_costs(
        model,
        r_multiple_gross=Decimal("1"),
        stop_distance_usd=Decimal("5"),
        position_size_oz=Decimal("3"),
        exit_was_stopped=False,
    )

    assert three_oz.gross_usd == one_oz.gross_usd * 3
    assert three_oz.costs.spread_usd == one_oz.costs.spread_usd * 3
    # R-multiple terms are size-independent: scaling size scales money,
    # not the realized R.
    assert three_oz.net_r_after_costs == one_oz.net_r_after_costs


def test_usd_to_account_currency_with_no_fx_margin_is_a_plain_conversion():
    model = CostModel(usd_to_ils=Decimal("3.70"), fx_margin_pct=Decimal("0"))
    assert usd_to_account_currency(model, Decimal("100")) == Decimal("370.00")
    assert usd_to_account_currency(model, Decimal("-100")) == Decimal("-370.00")


def test_usd_to_account_currency_fx_margin_always_favors_the_broker():
    model = CostModel(usd_to_ils=Decimal("3.70"), fx_margin_pct=Decimal("0.01"))

    profit_ils = usd_to_account_currency(model, Decimal("100"))
    loss_ils = usd_to_account_currency(model, Decimal("-100"))

    assert profit_ils < Decimal("100") * Decimal("3.70")  # worse rate on a profit
    assert loss_ils < Decimal("-100") * Decimal("3.70")  # costs more ILS to cover a loss


def test_cost_model_from_broker_config_uses_the_configured_numbers():
    broker_config = load_broker_config()
    model = CostModel.from_broker_config(broker_config)

    assert model.default_spread_usd == Decimal("0.50")
    assert model.usd_per_oz_per_usd_move == Decimal("1.0")
    assert model.tax_rate == Decimal("0.25")
    assert model.usd_to_ils == Decimal("3.50")


def test_cost_model_from_broker_config_can_override_the_fx_rate():
    broker_config = load_broker_config()
    model = CostModel.from_broker_config(broker_config, usd_to_ils=Decimal("3.75"))

    assert model.usd_to_ils == Decimal("3.75")
