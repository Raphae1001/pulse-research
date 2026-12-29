"""Marks a derived (M5/M15/...) bar as "incomplete" when too few of its
underlying M1 minutes were actually present, so a strategy never trades
off a bar that is mostly missing data pretending to be a normal bar.

Threshold is deliberately on the underlying M1 count, not on anything
derived from it: a bucket with 3 of 5 M1 minutes still produces an OHLC
bar in `aggregate.py` (open/high/low/close all exist), but it is not a
real 5-minute bar and must not drive a trading decision.
"""

import math
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from pulse.db.models import Candle
from pulse.marketdata.importer import TIMEFRAME_M1

# Expected M1 minutes per bucket for each derived timeframe.
EXPECTED_M1_COUNT: dict[str, int] = {"M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}

# The gate: M5 needs >=4/5, M15 needs >=12/15 -- both 80%.
MIN_COMPLETE_RATIO = 0.8


def min_complete_count(timeframe: str) -> int:
    return math.ceil(EXPECTED_M1_COUNT[timeframe] * MIN_COMPLETE_RATIO)


def m1_bar_counts(
    session: Session, instrument: str, timeframe: str, start: date, end: date
) -> pd.Series:
    """How many M1 minutes actually back each `timeframe` bucket in
    `[start, end]`, indexed by the bucket's open timestamp (left-closed,
    same convention as `aggregate.py`'s resample).
    """
    start_ts = datetime.combine(start, datetime.min.time())
    end_ts = datetime.combine(end + timedelta(days=1), datetime.min.time())
    rows = session.execute(
        select(Candle.ts).where(
            Candle.instrument == instrument,
            Candle.timeframe == TIMEFRAME_M1,
            Candle.ts >= start_ts,
            Candle.ts < end_ts,
        )
    ).all()
    if not rows:
        return pd.Series(dtype=int)

    idx = pd.DatetimeIndex([r[0] for r in rows], tz="UTC").sort_values()
    ones = pd.Series(1, index=idx)
    rule = {"M5": "5min", "M15": "15min", "H1": "1h", "H4": "4h", "D1": "1D"}[timeframe]
    return ones.resample(rule, label="left", closed="left").sum().astype(int)


def incomplete_mask(counts: pd.Series, timeframe: str) -> pd.Series:
    """True where a bucket has fewer M1 minutes than the completeness floor."""
    return counts < min_complete_count(timeframe)
