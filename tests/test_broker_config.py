from datetime import time
from decimal import Decimal

from pulse.broker_config import DEFAULT_BROKER_CONFIG_PATH, load_broker_config


def test_loads_the_example_config_file():
    config = load_broker_config()

    assert config.instrument == "XAUUSD"
    assert config.contract.min_size_oz == Decimal("1")
    assert config.leverage.ratio == 100
    assert config.spread.default_usd == Decimal("0.50")
    assert config.overnight_financing.buy_pct_per_day == Decimal("-0.02")
    assert config.trading_hours.timezone == "Asia/Jerusalem"
    assert config.trading_hours.daily_pause.start_local_time == time(0, 0)
    assert config.tax.withholding_rate == Decimal("0.25")
    assert config.account.currency == "ILS"
    assert config.account.usd_to_ils == Decimal("3.50")


def test_spread_for_hour_falls_back_to_default_when_no_override_is_set():
    config = load_broker_config()
    assert config.spread.for_hour_utc(13) == config.spread.default_usd


def test_default_path_points_at_the_example_file_labelled_fictitious():
    assert DEFAULT_BROKER_CONFIG_PATH.name == "broker_example.yaml"
    assert DEFAULT_BROKER_CONFIG_PATH.read_text().startswith("# FICTITIOUS")
