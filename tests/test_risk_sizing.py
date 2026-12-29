from decimal import Decimal

from pulse.broker_config import load_broker_config
from pulse.risk.limits import RiskLimits
from pulse.risk.sizing import size_position

BROKER_CONFIG = load_broker_config()
USD_TO_ILS = Decimal("3.50")
PRICE_USD = Decimal("2000")


def test_stop_distance_is_a_fixed_fraction_of_the_real_margin():
    limits = RiskLimits()
    decision = size_position(
        risk_limits=limits, broker_config=BROKER_CONFIG, price_usd=PRICE_USD,
        usd_to_ils=USD_TO_ILS,
    )
    # 0.30 x 1% margin x $2000 = $6.00
    expected = limits.stop_pct_of_margin * BROKER_CONFIG.leverage.initial_margin_pct * PRICE_USD
    assert decision.stop_distance_usd == expected


def test_take_profit_distance_is_take_profit_r_times_the_stop():
    limits = RiskLimits()
    decision = size_position(
        risk_limits=limits, broker_config=BROKER_CONFIG, price_usd=PRICE_USD,
        usd_to_ils=USD_TO_ILS,
    )
    assert decision.take_profit_distance_usd == limits.take_profit_r * decision.stop_distance_usd


def test_size_is_always_the_broker_minimum_never_scaled_up():
    decision = size_position(
        risk_limits=RiskLimits(), broker_config=BROKER_CONFIG, price_usd=PRICE_USD,
        usd_to_ils=USD_TO_ILS,
    )
    assert decision.size_oz == BROKER_CONFIG.contract.min_size_oz


def test_size_stays_the_minimum_even_at_a_much_higher_price():
    low_price = size_position(
        risk_limits=RiskLimits(), broker_config=BROKER_CONFIG, price_usd=Decimal("2000"),
        usd_to_ils=USD_TO_ILS,
    )
    high_price = size_position(
        risk_limits=RiskLimits(), broker_config=BROKER_CONFIG, price_usd=Decimal("8000"),
        usd_to_ils=USD_TO_ILS,
    )
    assert low_price.size_oz == high_price.size_oz == BROKER_CONFIG.contract.min_size_oz
    assert high_price.stop_distance_usd > low_price.stop_distance_usd  # the $ stop still scales


def test_risk_ils_is_risk_usd_converted_at_the_given_rate():
    decision = size_position(
        risk_limits=RiskLimits(), broker_config=BROKER_CONFIG, price_usd=PRICE_USD,
        usd_to_ils=USD_TO_ILS,
    )
    per_oz = BROKER_CONFIG.contract.usd_per_oz_per_usd_move
    expected_risk_usd = decision.size_oz * decision.stop_distance_usd * per_oz
    assert decision.risk_usd == expected_risk_usd
    assert decision.risk_ils == expected_risk_usd * USD_TO_ILS


def test_a_larger_stop_pct_of_margin_widens_the_stop_proportionally():
    narrow = size_position(
        risk_limits=RiskLimits(stop_pct_of_margin=Decimal("0.15")), broker_config=BROKER_CONFIG,
        price_usd=PRICE_USD, usd_to_ils=USD_TO_ILS,
    )
    wide = size_position(
        risk_limits=RiskLimits(stop_pct_of_margin=Decimal("0.30")), broker_config=BROKER_CONFIG,
        price_usd=PRICE_USD, usd_to_ils=USD_TO_ILS,
    )
    assert wide.stop_distance_usd == narrow.stop_distance_usd * 2
