"""Re-reads, for display only, the indicator values behind one signal:
the same indicator functions and default thresholds as
`pulse.strategy.signals`, which this module never changes or calls back
into. A condition that reads `met=False` would mean the two drifted
apart (tests/test_demo.py guards against that).
"""

from dataclasses import dataclass

import pandas as pd

from pulse.strategy import indicators
from pulse.strategy.signals import as_of_last_closed


@dataclass(frozen=True)
class Condition:
    label: str
    value: str
    met: bool


def explain_signal(
    strategy: str, direction: str, ts, trigger: pd.DataFrame, filter_: pd.DataFrame
) -> list[Condition]:
    return _EXPLAINERS[strategy](direction == "long", ts, trigger, filter_)


def _atr(trigger: pd.DataFrame) -> pd.Series:
    return indicators.atr(trigger["high"], trigger["low"], trigger["close"], 14)


def _trend_pullback(long, ts, trigger, filter_) -> list[Condition]:
    emas = [
        as_of_last_closed(indicators.ema(filter_["close"], span), trigger.index).loc[ts]
        for span in (20, 50, 200)
    ]
    fast, mid, slow = emas
    ema20 = indicators.ema(trigger["close"], 20)
    rsi = indicators.rsi(trigger["close"], 14).loc[ts]
    touched = (trigger["low"] <= ema20) if long else (trigger["high"] >= ema20)
    close = trigger["close"].loc[ts]
    op = ">" if long else "<"
    return [
        Condition(
            f"1-hour trend is {'up' if long else 'down'}: EMA20 {op} EMA50 {op} EMA200",
            f"{fast:.2f} / {mid:.2f} / {slow:.2f}",
            bool(fast > mid > slow if long else fast < mid < slow),
        ),
        Condition(
            f"Price {'dipped' if long else 'rose'} to the 5-minute EMA20, or "
            f"{'below' if long else 'above'} it, within the last 5 bars",
            f"{int(touched.loc[:ts].tail(5).sum())} of 5 bars",
            bool(touched.loc[:ts].tail(5).any()),
        ),
        Condition(
            f"Signal bar closed {'above' if long else 'below'} the 5-minute EMA20",
            f"close {close:.2f}, EMA20 {ema20.loc[ts]:.2f}",
            bool(close > ema20.loc[ts] if long else close < ema20.loc[ts]),
        ),
        Condition(
            f"Momentum agrees: 5-minute RSI(14) {op} 50",
            f"{rsi:.1f}",
            bool(rsi > 50 if long else rsi < 50),
        ),
    ]


def _breakout_retest(long, ts, trigger, filter_) -> list[Condition]:
    adx = as_of_last_closed(
        indicators.adx(filter_["high"], filter_["low"], filter_["close"], 14)["adx"], trigger.index
    )
    channel = indicators.donchian(trigger["high"], trigger["low"], 20)
    level = channel["upper"] if long else channel["lower"]
    close, atr = trigger["close"], _atr(trigger)
    extreme = trigger["low"] if long else trigger["high"]
    sign = 1 if long else -1

    def broke(i: int) -> bool:
        return sign * close.iloc[i] > sign * level.iloc[i] and atr.iloc[i] > 0

    def held(i: int, k: int) -> bool:
        """Bar `k` came back within half an ATR of the level broken on
        bar `i`, and still closed beyond it."""
        return (
            adx.iloc[k] > 20
            and sign * extreme.iloc[k] <= sign * level.iloc[i] + 0.5 * atr.iloc[i]
            and sign * close.iloc[k] > sign * level.iloc[i]
        )

    j = trigger.index.get_loc(ts)
    # One signal per breakout, on its first retest that holds: a breakout
    # already used by an earlier bar did not cause this signal.
    cause = next(
        (
            i
            for i in range(max(0, j - 5), j)
            if broke(i) and held(i, j) and not any(held(i, k) for k in range(i + 1, j))
        ),
        None,
    )
    found = cause is not None
    return [
        Condition(
            "1-hour market is active: ADX(14) > 20", f"{adx.iloc[j]:.1f}", bool(adx.iloc[j] > 20)
        ),
        Condition(
            f"Price broke the 20-bar {'high' if long else 'low'} within the last 5 bars",
            f"broken level {level.iloc[cause]:.2f}" if found else "not found",
            found,
        ),
        Condition(
            "Price came back to that level and it held",
            f"{'low' if long else 'high'} {extreme.iloc[j]:.2f}, close {close.iloc[j]:.2f}",
            found,
        ),
    ]


def _volatility_expansion(long, ts, trigger, filter_) -> list[Condition]:
    bands = indicators.bollinger(trigger["close"], 20)
    width = (bands["upper"] - bands["lower"]) / bands["mid"]
    atr = _atr(trigger)
    true_range = indicators.true_range(trigger["high"], trigger["low"], trigger["close"])
    prev_width = width.shift(1).loc[ts]
    floor = width.shift(1).rolling(20).min().loc[ts]
    tr, prev_atr = true_range.loc[ts], atr.shift(1).loc[ts]
    bar = trigger.loc[ts]
    return [
        Condition(
            "Volatility was compressed: Bollinger width at a 20-bar low",
            f"{prev_width:.5f} (low {floor:.5f})",
            bool(prev_width <= floor),
        ),
        Condition(
            "Then a bar with more than 1.5 times the average range",
            f"range {tr:.2f}, average {prev_atr:.2f}",
            bool(tr > 1.5 * prev_atr),
        ),
        Condition(
            f"Direction of that bar: {'up' if long else 'down'}",
            f"open {bar['open']:.2f}, close {bar['close']:.2f}",
            bool((bar["close"] > bar["open"]) == long),
        ),
    ]


_EXPLAINERS = {
    "trend_pullback": _trend_pullback,
    "breakout_retest": _breakout_retest,
    "volatility_expansion": _volatility_expansion,
}
