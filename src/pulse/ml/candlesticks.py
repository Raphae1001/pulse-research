"""Candlestick pattern features: engulfing, hammer, pin bar, doji,
inside bar. Every function here looks only at the current bar (and, for
the two-bar patterns, the one immediately before it), so point-in-time
safety is trivial: nothing ever looks forward. Standard,
widely-documented shape definitions -- a reasonable first pass, not
tuned, and detecting a shape is not itself a claim that it predicts
anything (that's for the model to learn or not).
"""

import numpy as np
import pandas as pd

DOJI_MAX_BODY_FRACTION_OF_RANGE = 0.1
HAMMER_MIN_WICK_TO_BODY_RATIO = 2.0
HAMMER_MAX_OPPOSITE_WICK_FRACTION_OF_RANGE = 0.1
PIN_BAR_MIN_WICK_TO_BODY_RATIO = 2.0


def _body_and_range(open_: pd.Series, high: pd.Series, low: pd.Series, close: pd.Series):
    body = (close - open_).abs()
    # np.nan, not pd.NA: replace(0.0, pd.NA) upcasts a float64 Series to
    # object dtype, and the subsequent .astype(float) crashes outright
    # when EVERY bar in the series has zero range (found via a fully
    # flat synthetic test fixture) -- np.nan keeps it float64 throughout.
    bar_range = (high - low).replace(0.0, np.nan)
    return body, bar_range


def doji(open_: pd.Series, high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    body, bar_range = _body_and_range(open_, high, low, close)
    return (body / bar_range).fillna(0.0) <= DOJI_MAX_BODY_FRACTION_OF_RANGE


def hammer(open_: pd.Series, high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    """Small body near the TOP of the range, a long lower wick, almost
    no upper wick -- a bullish-reversal shape regardless of trend
    context (the model can learn when the context matters)."""
    body, bar_range = _body_and_range(open_, high, low, close)
    body_top = pd.concat([open_, close], axis=1).max(axis=1)
    body_bottom = pd.concat([open_, close], axis=1).min(axis=1)
    lower_wick = body_bottom - low
    upper_wick = high - body_top
    return (
        (lower_wick >= HAMMER_MIN_WICK_TO_BODY_RATIO * body.clip(lower=1e-12))
        & ((upper_wick / bar_range).fillna(0.0) <= HAMMER_MAX_OPPOSITE_WICK_FRACTION_OF_RANGE)
    ).fillna(False)


def shooting_star(open_: pd.Series, high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    """The hammer's mirror: small body near the BOTTOM of the range,
    a long upper wick -- a bearish-reversal shape."""
    body, bar_range = _body_and_range(open_, high, low, close)
    body_top = pd.concat([open_, close], axis=1).max(axis=1)
    body_bottom = pd.concat([open_, close], axis=1).min(axis=1)
    lower_wick = body_bottom - low
    upper_wick = high - body_top
    return (
        (upper_wick >= HAMMER_MIN_WICK_TO_BODY_RATIO * body.clip(lower=1e-12))
        & ((lower_wick / bar_range).fillna(0.0) <= HAMMER_MAX_OPPOSITE_WICK_FRACTION_OF_RANGE)
    ).fillna(False)


def pin_bar(open_: pd.Series, high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    """Either wick shape (hammer- or shooting-star-like), in one
    combined "rejection bar" feature -- the general pin bar concept."""
    return hammer(open_, high, low, close) | shooting_star(open_, high, low, close)


def bullish_engulfing(
    open_: pd.Series, high: pd.Series, low: pd.Series, close: pd.Series
) -> pd.Series:
    del high, low
    prev_bearish = open_.shift(1) > close.shift(1)
    curr_bullish = close > open_
    engulfs = (open_ <= close.shift(1)) & (close >= open_.shift(1))
    return (prev_bearish & curr_bullish & engulfs).fillna(False)


def bearish_engulfing(
    open_: pd.Series, high: pd.Series, low: pd.Series, close: pd.Series
) -> pd.Series:
    del high, low
    prev_bullish = close.shift(1) > open_.shift(1)
    curr_bearish = open_ > close
    engulfs = (open_ >= close.shift(1)) & (close <= open_.shift(1))
    return (prev_bullish & curr_bearish & engulfs).fillna(False)


def inside_bar(open_: pd.Series, high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    del open_, close
    return ((high <= high.shift(1)) & (low >= low.shift(1))).fillna(False)


def candlestick_features(
    open_: pd.Series, high: pd.Series, low: pd.Series, close: pd.Series
) -> pd.DataFrame:
    """All candlestick pattern flags as one frame, indexed like the
    input bars -- boolean columns, ready to use as model features."""
    return pd.DataFrame(
        {
            "candle_doji": doji(open_, high, low, close),
            "candle_hammer": hammer(open_, high, low, close),
            "candle_shooting_star": shooting_star(open_, high, low, close),
            "candle_pin_bar": pin_bar(open_, high, low, close),
            "candle_bullish_engulfing": bullish_engulfing(open_, high, low, close),
            "candle_bearish_engulfing": bearish_engulfing(open_, high, low, close),
            "candle_inside_bar": inside_bar(open_, high, low, close),
        },
        index=close.index,
    )
