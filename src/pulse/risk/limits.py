"""Deterministic Risk Engine limits: independent of any ML signal, no
model or strategy can loosen them. A candidate either passes every rule
derived from these limits or is rejected with a reason.

Risk is measured in % of the MISE (the margin the broker actually
blocks for the position), not in % of capital -- since 2026-11-12 this
replaces an earlier capital-percentage framework (`target_risk_pct`/
`max_risk_pct`/`daily_loss_lock_pct`) entirely. `min_hold_minutes`,
`macro_blackout_minutes`, `max_new_positions_per_day` and the
no-overnight cutoff were never capital-percentage rules, so that change
left them untouched.
"""

from dataclasses import dataclass
from datetime import time
from decimal import Decimal

# Hard floor: no RiskLimits, however it's configured, can go below this.
# The code itself refuses -- it is not just a config default someone
# could override. Leaves room for a broker's anti-scalping clause.
MIN_HOLD_FLOOR_MINUTES = 5


@dataclass(frozen=True)
class RiskLimits:
    # Stop is FIXED at this fraction of the instrument's real margin
    # requirement (not a ceiling on a variable, e.g. ATR-based, stop --
    # always exactly this).
    stop_pct_of_margin: Decimal = Decimal("0.30")
    # TP = take_profit_r * stop. Combined with stop_pct_of_margin=0.30,
    # 1.67 makes TP land on 50% of the mise in the default case.
    # docs/f_protocol.md plans to compare 1.67/2.0/2.5 here.
    take_profit_r: Decimal = Decimal("1.67")

    max_new_positions_per_day: int = 3
    # Stop for the day after this many full stop-losses,
    # regardless of how many of the day's positions are still available.
    max_stops_per_day: int = 2
    # Pause every signal once today's net loss reaches this many units
    # of account currency -- an absolute amount, not a % of capital.
    # Resets at local midnight like the position/stop counters above
    # (not a standing circuit breaker). EXAMPLE VALUE: set your own.
    daily_loss_pause_ils: Decimal = Decimal("200")

    min_hold_minutes: int = 15
    macro_blackout_minutes: int = 15
    no_overnight_cutoff_local_time: time = time(23, 30)

    def __post_init__(self) -> None:
        if self.min_hold_minutes < MIN_HOLD_FLOOR_MINUTES:
            raise ValueError(
                f"min_hold_minutes cannot go below the hard floor of "
                f"{MIN_HOLD_FLOOR_MINUTES} minutes"
            )
        if self.stop_pct_of_margin <= 0:
            raise ValueError("stop_pct_of_margin must be positive")
        if self.take_profit_r <= 0:
            raise ValueError("take_profit_r must be positive")
        if self.max_stops_per_day < 1:
            raise ValueError("max_stops_per_day must be at least 1")
        if self.daily_loss_pause_ils <= 0:
            raise ValueError("daily_loss_pause_ils must be positive")
