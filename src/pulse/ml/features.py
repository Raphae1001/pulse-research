"""Assembles every point-in-time feature group into one frame on the
trigger (M5) grid -- the model's actual input. Each group is its own tested
module (`candlesticks`, `chart_patterns`, `structure`, `context`,
`timeframe_indicators`); this just concatenates them side by side (each
emits distinctly-prefixed column names, so there is nothing to collide).
"""

from datetime import datetime

import pandas as pd

from pulse.ml.candlesticks import candlestick_features
from pulse.ml.chart_patterns import chart_pattern_features
from pulse.ml.context import context_features
from pulse.ml.structure import structure_features
from pulse.ml.timeframe_indicators import timeframe_indicator_features

TIMEFRAMES = ("m5", "m15", "h1", "h4", "d1")


def build_feature_frame(
    trigger: pd.DataFrame,
    *,
    timeframe_ohlc: dict[str, pd.DataFrame],
    macro_events: list[datetime] | None = None,
    observed_spread: pd.Series | None = None,
    other_instrument_close: pd.Series | None = None,
) -> pd.DataFrame:
    """`trigger` is the M5 mid-OHLC frame candidates are generated on
    (`pulse.ml.candidates`). `timeframe_ohlc` maps a timeframe name
    ("m5"/"m15"/"h1"/"h4"/"d1") to that timeframe's own OHLC frame --
    "m5" should be `trigger` itself; any timeframe missing or empty is
    simply skipped (its columns absent, not filled with NaN), so a
    caller that doesn't have M15/D1 loaded yet can still build a
    smaller, valid frame.
    """
    pieces = [
        candlestick_features(trigger["open"], trigger["high"], trigger["low"], trigger["close"]),
        chart_pattern_features(trigger),
        structure_features(trigger),
        context_features(
            trigger, macro_events=macro_events, observed_spread=observed_spread,
            other_instrument_close=other_instrument_close,
        ),
    ]
    for tf in TIMEFRAMES:
        ohlc = timeframe_ohlc.get(tf)
        if ohlc is None or ohlc.empty:
            continue
        pieces.append(
            timeframe_indicator_features(
                trigger.index, ohlc, prefix=tf, is_trigger_timeframe=(tf == "m5"),
            )
        )
    return pd.concat(pieces, axis=1)
