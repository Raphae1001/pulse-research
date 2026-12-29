"""Triple-barrier labeling: TP, SL, max duration, in R-multiples.

Unlike `indicators.py`, this module looks *forward* from a signal on
purpose: it determines a historical signal's realized outcome, which is
exactly what labeling means and is not a point-in-time violation. A
*feature* computed for a strategy to act on must never see the future;
a *label* describing what happened after a signal is supposed to.
"""

from dataclasses import dataclass
from typing import Literal

import pandas as pd

from pulse.strategy.costs import Direction

Outcome = Literal["tp", "sl", "time"]


@dataclass(frozen=True)
class TripleBarrierResult:
    outcome: Outcome
    exit_ts: pd.Timestamp
    exit_price: float
    bars_held: int
    r_multiple: float


def label_triple_barrier(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    *,
    entry_index: int,
    entry_price: float,
    direction: Direction,
    stop_distance: float,
    take_profit_r: float,
    max_bars: int,
    min_hold_bars: int = 0,
) -> TripleBarrierResult:
    """Label one signal by walking forward from the bar *after*
    `entry_index` (an integer position into `high`/`low`/`close`, which
    must share the same index) until TP, SL, or `max_bars` is reached.

    If a single bar's range touches both TP and SL, SL wins -- the
    conservative assumption when intrabar order is unknown.

    `min_hold_bars` enforces a minimum holding time (brokers may forbid
    scalping) -- but **only for voluntary exits**. The stop-loss is a real
    order sitting at the broker from the moment the position opens, so it
    is checked from the very first bar and can resolve "sl" at any time,
    including inside the minimum hold: ignoring it there would understate
    real losses. TP and the time barrier are the voluntary exits -- they
    simply don't exist yet before `min_hold_bars` elapses: a bar that would
    have touched TP during that window changes nothing, and once the gate
    opens, TP is evaluated against that later bar's own price, never the
    level touched earlier. (If the data genuinely runs out before
    `min_hold_bars`, the position is marked closed at whatever bar is left;
    that is a data-boundary limit, not a case the policy can do anything
    about.)
    """
    if stop_distance <= 0:
        raise ValueError("stop_distance must be positive -- it is the definition of 1R")
    if min_hold_bars < 0:
        raise ValueError("min_hold_bars cannot be negative")
    if max_bars < min_hold_bars:
        raise ValueError(
            "max_bars must be >= min_hold_bars -- can't force an exit before the minimum hold"
        )

    if direction == "long":
        tp_price = entry_price + take_profit_r * stop_distance
        sl_price = entry_price - stop_distance
    else:
        tp_price = entry_price - take_profit_r * stop_distance
        sl_price = entry_price + stop_distance

    last_index = min(entry_index + max_bars, len(close) - 1)

    for bars_held, i in enumerate(range(entry_index + 1, last_index + 1), start=1):
        bar_high, bar_low = high.iloc[i], low.iloc[i]

        # The stop-loss order is live at the broker from bar 1 -- always
        # checked, minimum hold or not.
        hit_sl = bar_low <= sl_price if direction == "long" else bar_high >= sl_price
        if hit_sl:
            return TripleBarrierResult(
                outcome="sl",
                exit_ts=close.index[i],
                exit_price=sl_price,
                bars_held=bars_held,
                r_multiple=-1.0,
            )

        if bars_held <= min_hold_bars:
            continue  # TP and the time barrier don't exist yet

        hit_tp = bar_high >= tp_price if direction == "long" else bar_low <= tp_price
        if hit_tp:
            return TripleBarrierResult(
                outcome="tp",
                exit_ts=close.index[i],
                exit_price=tp_price,
                bars_held=bars_held,
                r_multiple=take_profit_r,
            )

    exit_price = close.iloc[last_index]
    r_multiple = (
        (exit_price - entry_price) / stop_distance
        if direction == "long"
        else (entry_price - exit_price) / stop_distance
    )
    return TripleBarrierResult(
        outcome="time",
        exit_ts=close.index[last_index],
        exit_price=exit_price,
        bars_held=last_index - entry_index,
        r_multiple=r_multiple,
    )


def label_trailing_stop(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    *,
    entry_index: int,
    entry_price: float,
    direction: Direction,
    stop_distance: float,
    max_bars: int,
    min_hold_bars: int = 0,
    breakeven_trigger_r: float = 1.0,
) -> TripleBarrierResult:
    """The `STOP_SUIVEUR` exit variant (parameters fixed before any test,
    see `docs/f_protocol.md`): no fixed take-profit. Once the
    price has moved `breakeven_trigger_r` R in favor at any bar's own
    best extreme, the stop moves to `entry_price` (breakeven) for every
    bar after that -- a one-shot move, never trailed further, and
    never moved back down. Otherwise identical to `label_triple_barrier`:
    the original stop is live from bar 1 (checked before this bar's own
    breakeven trigger can apply), `min_hold_bars` only gates the
    voluntary time-barrier exit, and running out of bars exits at the
    last close.
    """
    if stop_distance <= 0:
        raise ValueError("stop_distance must be positive -- it is the definition of 1R")
    if min_hold_bars < 0:
        raise ValueError("min_hold_bars cannot be negative")
    if max_bars < min_hold_bars:
        raise ValueError(
            "max_bars must be >= min_hold_bars -- can't force an exit before the minimum hold"
        )
    if breakeven_trigger_r <= 0:
        raise ValueError("breakeven_trigger_r must be positive")

    sl_price = entry_price - stop_distance if direction == "long" else entry_price + stop_distance
    breakeven_price = entry_price
    trigger_distance = breakeven_trigger_r * stop_distance

    last_index = min(entry_index + max_bars, len(close) - 1)
    stop_at_breakeven = False

    for bars_held, i in enumerate(range(entry_index + 1, last_index + 1), start=1):
        bar_high, bar_low = high.iloc[i], low.iloc[i]
        current_stop = breakeven_price if stop_at_breakeven else sl_price

        hit_stop = bar_low <= current_stop if direction == "long" else bar_high >= current_stop
        if hit_stop:
            # A real stop ORDER is hit at the broker either way (just at a
            # better price once moved to breakeven) -- "sl" is still the
            # right outcome for cost modeling (apply_costs's slippage-on-
            # stop convention applies to any stop fill, not only a losing one).
            r_multiple = (
                (current_stop - entry_price) / stop_distance
                if direction == "long"
                else (entry_price - current_stop) / stop_distance
            )
            return TripleBarrierResult(
                outcome="sl",
                exit_ts=close.index[i], exit_price=current_stop,
                bars_held=bars_held, r_multiple=r_multiple,
            )

        if bars_held <= min_hold_bars:
            continue  # the breakeven move and the time barrier are voluntary

        favorable_extreme = bar_high if direction == "long" else bar_low
        moved_favorably = (
            favorable_extreme - entry_price if direction == "long"
            else entry_price - favorable_extreme
        )
        if moved_favorably >= trigger_distance:
            stop_at_breakeven = True

    exit_price = close.iloc[last_index]
    r_multiple = (
        (exit_price - entry_price) / stop_distance
        if direction == "long"
        else (entry_price - exit_price) / stop_distance
    )
    return TripleBarrierResult(
        outcome="time",
        exit_ts=close.index[last_index],
        exit_price=exit_price,
        bars_held=last_index - entry_index,
        r_multiple=r_multiple,
    )
