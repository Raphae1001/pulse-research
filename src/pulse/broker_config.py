"""Loads `config/broker_example.yaml`: the broker terms `CostModel`
(`pulse.strategy.costs`) and the Risk Engine rules (`pulse.risk`) are
built from, instead of each guessing its own numbers. The values
shipped in that file are FICTITIOUS: replace them with your own
broker's terms before reading anything into a cost or a position size.
"""

from datetime import time
from decimal import Decimal
from pathlib import Path

import yaml
from pydantic import BaseModel

DEFAULT_BROKER_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "broker_example.yaml"


class Contract(BaseModel):
    min_size_oz: Decimal
    size_increment_oz: Decimal
    usd_per_oz_per_usd_move: Decimal


class Leverage(BaseModel):
    ratio: int
    initial_margin_pct: Decimal
    maintenance_margin_pct: Decimal


class Spread(BaseModel):
    min_usd: Decimal
    max_usd: Decimal
    default_usd: Decimal
    by_hour_utc: dict[int, Decimal] = {}

    def for_hour_utc(self, hour: int) -> Decimal:
        return self.by_hour_utc.get(hour, self.default_usd)


class OvernightFinancing(BaseModel):
    buy_pct_per_day: Decimal
    sell_pct_per_day: Decimal
    applied_at_local_time: time
    timezone: str
    applies_weekends_and_holidays: bool


class DailyPause(BaseModel):
    start_local_time: time
    end_local_time: time


class TradingHours(BaseModel):
    timezone: str
    open_local_time: time
    close_local_time: time
    daily_pause: DailyPause


class Tax(BaseModel):
    withholding_rate: Decimal


class Account(BaseModel):
    currency: str
    usd_to_ils: Decimal
    fx_margin_pct: Decimal


class BrokerConfig(BaseModel):
    instrument: str
    quote_currency: str
    contract: Contract
    leverage: Leverage
    spread: Spread
    overnight_financing: OvernightFinancing
    trading_hours: TradingHours
    tax: Tax
    account: Account


def load_broker_config(path: Path = DEFAULT_BROKER_CONFIG_PATH) -> BrokerConfig:
    with path.open() as f:
        raw = yaml.safe_load(f)
    return BrokerConfig.model_validate(raw)
