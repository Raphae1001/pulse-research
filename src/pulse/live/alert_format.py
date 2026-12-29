"""Shared alert-content computation: stop/TP as absolute prices, risk
and gain in ILS and in % of the mise (the margin posted). Used by the
`/signals` endpoint (`pulse.api.live_routes`).
"""

from dataclasses import dataclass
from decimal import Decimal

from pulse.db.models import TradeRecord
from pulse.live.config import LIVE_INSTRUMENTS_BY_NAME, RISK_LIMITS
from pulse.risk.sizing import size_position

PRICE_PLACES = Decimal("0.00001")


@dataclass(frozen=True)
class AlertFields:
    direction_label: str
    stop_price: Decimal
    take_profit_price: Decimal
    size_oz: Decimal | None
    stake_ils: Decimal | None
    stop_loss_ils: Decimal | None
    stop_loss_pct_of_mise: Decimal | None
    take_profit_gain_ils: Decimal | None
    take_profit_gain_pct_of_mise: Decimal | None


def compute_alert_fields(trade: TradeRecord) -> AlertFields:
    config = LIVE_INSTRUMENTS_BY_NAME.get(trade.instrument)

    stop_price = (
        trade.entry_price - trade.stop_distance if trade.direction == "long"
        else trade.entry_price + trade.stop_distance
    ).quantize(PRICE_PLACES)
    take_profit_distance = trade.stop_distance * trade.take_profit_r
    take_profit_price = (
        trade.entry_price + take_profit_distance if trade.direction == "long"
        else trade.entry_price - take_profit_distance
    ).quantize(PRICE_PLACES)

    size_oz = stake_ils = None
    stop_loss_ils = stop_loss_pct_of_mise = None
    take_profit_gain_ils = take_profit_gain_pct_of_mise = None

    if config is not None and not config.capital_independent:
        size_decision = size_position(
            risk_limits=RISK_LIMITS, broker_config=config.broker_config,
            price_usd=trade.entry_price, usd_to_ils=config.cost_model.usd_to_ils,
        )
        size_oz = size_decision.size_oz
        mise_usd = (
            trade.entry_price * size_oz * config.broker_config.leverage.initial_margin_pct
        )
        stake_ils = (mise_usd * config.cost_model.usd_to_ils).quantize(Decimal("0.01"))
        stop_loss_ils = size_decision.risk_ils.quantize(Decimal("0.01"))
        stop_loss_pct_of_mise = (size_decision.risk_usd / mise_usd * 100).quantize(Decimal("0.01"))
        take_profit_gain_usd = size_decision.risk_usd * trade.take_profit_r
        take_profit_gain_ils = (take_profit_gain_usd * config.cost_model.usd_to_ils).quantize(
            Decimal("0.01")
        )
        take_profit_gain_pct_of_mise = (take_profit_gain_usd / mise_usd * 100).quantize(
            Decimal("0.01")
        )

    return AlertFields(
        direction_label="ACHETE" if trade.direction == "long" else "VENDS",
        stop_price=stop_price, take_profit_price=take_profit_price,
        size_oz=size_oz, stake_ils=stake_ils,
        stop_loss_ils=stop_loss_ils, stop_loss_pct_of_mise=stop_loss_pct_of_mise,
        take_profit_gain_ils=take_profit_gain_ils,
        take_profit_gain_pct_of_mise=take_profit_gain_pct_of_mise,
    )
