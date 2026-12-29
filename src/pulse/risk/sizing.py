"""Stop/take-profit distance and position size, derived purely from the
margin posted (the "mise"): the stop is always exactly
`risk_limits.stop_pct_of_margin` of the instrument's real margin
requirement at the current price, the take-profit is always
`risk_limits.take_profit_r` times that stop, and the position size is
always the broker's minimum tradable size -- never scaled up
automatically.

This replaces the old target-risk-percent-of-capital sizing entirely.
A candidate can no longer be rejected for sizing: there is nothing
left to compute that could fail (stop, TP and size are all fixed
functions of the price and the broker's own contract spec, never of
how much capital is available).
"""

from dataclasses import dataclass
from decimal import Decimal

from pulse.broker_config import BrokerConfig
from pulse.risk.limits import RiskLimits


@dataclass(frozen=True)
class SizeDecision:
    size_oz: Decimal
    stop_distance_usd: Decimal
    take_profit_distance_usd: Decimal
    risk_usd: Decimal  # what a full stop-loss costs, in USD
    risk_ils: Decimal  # the same, converted -- what the user actually feels


def size_position(
    *, risk_limits: RiskLimits, broker_config: BrokerConfig, price_usd: Decimal, usd_to_ils: Decimal
) -> SizeDecision:
    if price_usd <= 0:
        raise ValueError("price_usd must be positive")

    margin_pct = broker_config.leverage.initial_margin_pct
    stop_distance = risk_limits.stop_pct_of_margin * margin_pct * price_usd
    take_profit_distance = risk_limits.take_profit_r * stop_distance

    size = broker_config.contract.min_size_oz
    per_oz = broker_config.contract.usd_per_oz_per_usd_move
    risk_usd = size * stop_distance * per_oz

    return SizeDecision(
        size_oz=size,
        stop_distance_usd=stop_distance,
        take_profit_distance_usd=take_profit_distance,
        risk_usd=risk_usd,
        risk_ils=risk_usd * usd_to_ils,
    )
