"""EMA 20/50/200, RSI, MACD, ATR, ADX, Bollinger, Donchian and VWAP on M5,
M15, H1, H4 and D1. Each timeframe's own indicators are computed on that
timeframe's own OHLC bars, then reindexed onto the trigger (M5) grid with
`pulse.strategy.signals.as_of_last_closed` -- the same point-in-time join
the 3 rule-based strategies use for their own H1/H4 filter, so a
higher-timeframe bar's indicator value only becomes visible once that bar
has actually closed.

The trigger timeframe's own indicators need no such join (no leak
risk: they are computed directly from the same bars they're used on).
"""

import pandas as pd

from pulse.strategy import indicators
from pulse.strategy.signals import as_of_last_closed

EMA_SPANS = (20, 50, 200)
RSI_PERIOD = 14
ATR_PERIOD = 14
ADX_PERIOD = 14
BOLLINGER_PERIOD = 20
DONCHIAN_PERIOD = 20


def _raw_indicator_frame(ohlc: pd.DataFrame, *, volume: pd.Series | None = None) -> pd.DataFrame:
    close, high, low = ohlc["close"], ohlc["high"], ohlc["low"]
    out = {}
    for span in EMA_SPANS:
        out[f"ema_{span}"] = indicators.ema(close, span)
    out["rsi"] = indicators.rsi(close, RSI_PERIOD)
    macd = indicators.macd(close)
    out["macd"] = macd["macd"]
    out["macd_signal"] = macd["signal"]
    out["macd_histogram"] = macd["histogram"]
    out["atr"] = indicators.atr(high, low, close, ATR_PERIOD)
    out["adx"] = indicators.adx(high, low, close, ADX_PERIOD)["adx"]
    bollinger = indicators.bollinger(close, BOLLINGER_PERIOD)
    out["bollinger_mid"] = bollinger["mid"]
    out["bollinger_upper"] = bollinger["upper"]
    out["bollinger_lower"] = bollinger["lower"]
    donchian = indicators.donchian(high, low, DONCHIAN_PERIOD)
    out["donchian_upper"] = donchian["upper"]
    out["donchian_lower"] = donchian["lower"]
    if volume is not None:
        out["vwap"] = indicators.vwap_session(high, low, close, volume)
    return pd.DataFrame(out, index=ohlc.index)


def timeframe_indicator_features(
    trigger_index: pd.DatetimeIndex,
    ohlc: pd.DataFrame,
    *,
    prefix: str,
    volume: pd.Series | None = None,
    is_trigger_timeframe: bool = False,
) -> pd.DataFrame:
    """`ohlc` is the bars of ONE timeframe (e.g. H1); the result is
    indexed like `trigger_index` (M5), with every column prefixed
    (e.g. `h1_ema_20`). `is_trigger_timeframe=True` skips the as-of
    join (used for M5 itself, where `ohlc.index == trigger_index`
    already and no higher-timeframe leak is possible).
    """
    raw = _raw_indicator_frame(ohlc, volume=volume)
    if is_trigger_timeframe:
        aligned = raw.reindex(trigger_index)
    else:
        aligned = pd.DataFrame(
            {col: as_of_last_closed(raw[col], trigger_index) for col in raw.columns},
            index=trigger_index,
        )
    aligned.columns = [f"{prefix}_{col}" for col in aligned.columns]
    return aligned
