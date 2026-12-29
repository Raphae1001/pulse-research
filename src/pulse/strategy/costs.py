"""Cost model: spread, slippage, currency conversion, tax at source.

Strategies and the triple-barrier labeler work in R-multiples only, never
in fixed amounts of money. This module is where an R-multiple outcome is
translated into money, and the only place that does that translation --
everything here is Decimal, never float.

Most numbers come from the broker config (`config/broker_example.yaml`,
FICTITIOUS values) via `from_broker_config`. Two fields are placeholders
even with a real broker's terms: `usd_to_ils` (a fixed rate, not today's)
and `fx_margin_pct` (the broker's FX markup when the account currency isn't
USD -- assumed 0 until measured from a statement). Do not treat any
ILS-denominated metric as real performance until both are replaced with
real numbers.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from pulse.broker_config import BrokerConfig

Direction = Literal["long", "short"]


@dataclass(frozen=True)
class CostModel:
    default_spread_usd: Decimal = Decimal("0.50")  # example value
    slippage_usd: Decimal = Decimal("0.05")  # placeholder: extra slippage assumed on stop exits
    usd_to_ils: Decimal = Decimal("3.50")  # placeholder default: not today's real rate
    usd_per_oz_per_usd_move: Decimal = Decimal("1.0")  # 1 USD of P&L per ounce per $1 move
    tax_rate: Decimal = Decimal("0.25")
    fx_margin_pct: Decimal = Decimal("0")  # placeholder: the broker's FX markup isn't measured

    @classmethod
    def from_broker_config(
        cls, broker_config: "BrokerConfig", *, usd_to_ils: Decimal | None = None
    ) -> "CostModel":
        """Build a CostModel from the broker config. `usd_to_ils` overrides
        the config's placeholder default with today's real rate when the
        caller has one.
        """
        return cls(
            default_spread_usd=broker_config.spread.default_usd,
            usd_to_ils=usd_to_ils if usd_to_ils is not None else broker_config.account.usd_to_ils,
            usd_per_oz_per_usd_move=broker_config.contract.usd_per_oz_per_usd_move,
            tax_rate=broker_config.tax.withholding_rate,
            fx_margin_pct=broker_config.account.fx_margin_pct,
        )


@dataclass(frozen=True)
class TradeCosts:
    spread_usd: Decimal
    slippage_usd: Decimal

    @property
    def total_usd(self) -> Decimal:
        return self.spread_usd + self.slippage_usd


@dataclass(frozen=True)
class PnlBreakdown:
    position_size_oz: Decimal
    one_r_usd: Decimal
    gross_usd: Decimal
    costs: TradeCosts
    net_before_tax_usd: Decimal
    tax_usd: Decimal
    net_after_tax_usd: Decimal
    net_after_tax_ils: Decimal
    net_r_after_costs: Decimal
    spread_cost_r: Decimal


def effective_spread(model: CostModel, observed_spread: Decimal | None) -> Decimal:
    """The observed bid/ask spread at entry when we have one (from
    `candles.spread`), otherwise the configured default."""
    return observed_spread if observed_spread is not None else model.default_spread_usd


def trade_cost(
    model: CostModel,
    *,
    position_size_oz: Decimal,
    exit_was_stopped: bool,
    observed_spread: Decimal | None = None,
) -> TradeCosts:
    """Round-trip cost for one trade, scaled by position size: the
    spread is paid once per ounce (entering at ask/bid and exiting at
    bid/ask around a mid-price reference nets out to exactly one spread
    per ounce), plus stop slippage only if the exit was a stop-out (a
    limit/take-profit exit is assumed to fill cleanly).
    """
    spread_per_oz = effective_spread(model, observed_spread)
    slippage_per_oz = model.slippage_usd if exit_was_stopped else Decimal("0")
    return TradeCosts(
        spread_usd=spread_per_oz * position_size_oz,
        slippage_usd=slippage_per_oz * position_size_oz,
    )


def usd_to_account_currency(model: CostModel, amount_usd: Decimal) -> Decimal:
    """Convert a USD amount to ILS, applying the broker's FX markup (if
    ever measured) against the trader: a profit converts at a worse
    rate, a loss costs more ILS to cover -- never the other way round.
    """
    if amount_usd >= 0:
        rate = model.usd_to_ils * (1 - model.fx_margin_pct)
    else:
        rate = model.usd_to_ils * (1 + model.fx_margin_pct)
    return amount_usd * rate


def apply_costs(
    model: CostModel,
    *,
    r_multiple_gross: Decimal,
    stop_distance_usd: Decimal,
    position_size_oz: Decimal,
    exit_was_stopped: bool,
    observed_spread: Decimal | None = None,
) -> PnlBreakdown:
    """Convert a gross R-multiple outcome into gross/net USD and ILS,
    including tax at source on a net *profit* only (a loss is never
    taxed back into a smaller loss).
    """
    if stop_distance_usd <= 0:
        raise ValueError("stop_distance_usd must be positive -- it is the definition of 1R")
    if position_size_oz <= 0:
        raise ValueError("position_size_oz must be positive")

    one_r_usd = stop_distance_usd * model.usd_per_oz_per_usd_move * position_size_oz
    gross_usd = r_multiple_gross * one_r_usd

    costs = trade_cost(
        model,
        position_size_oz=position_size_oz,
        exit_was_stopped=exit_was_stopped,
        observed_spread=observed_spread,
    )
    net_before_tax_usd = gross_usd - costs.total_usd

    tax_usd = net_before_tax_usd * model.tax_rate if net_before_tax_usd > 0 else Decimal("0")
    net_after_tax_usd = net_before_tax_usd - tax_usd

    return PnlBreakdown(
        position_size_oz=position_size_oz,
        one_r_usd=one_r_usd,
        gross_usd=gross_usd,
        costs=costs,
        net_before_tax_usd=net_before_tax_usd,
        tax_usd=tax_usd,
        net_after_tax_usd=net_after_tax_usd,
        net_after_tax_ils=usd_to_account_currency(model, net_after_tax_usd),
        net_r_after_costs=net_after_tax_usd / one_r_usd,
        spread_cost_r=costs.spread_usd / one_r_usd,
    )
