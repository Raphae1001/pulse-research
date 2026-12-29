"""Cross-checks a histdata.com CSV export against already-imported
Dukascopy candles on their overlap window -- the only way to validate
trusting the CSV source for the period where Dukascopy data isn't
available at all, since we can't otherwise check that period directly.
"""

from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from pulse.db.models import Candle
from pulse.marketdata.csv_importer import SOURCE as CSV_SOURCE
from pulse.marketdata.csv_importer import read_histdata_zip
from pulse.marketdata.importer import TIMEFRAME_M1


@dataclass(frozen=True)
class ConsistencyReport:
    compared_bars: int
    mean_signed_diff: float
    mean_abs_diff: float
    median_abs_diff: float
    p95_abs_diff: float
    max_abs_diff: float
    mean_pct_diff: float


# Shifts tested to rule out a timezone/alignment bug in the CSV timestamps:
# +/-1,2 minutes (off-by-a-few alignment) and +/-1 hour (a DST/UTC-offset bug).
TIME_SHIFTS_MINUTES: tuple[int, ...] = (-60, -2, -1, 0, 1, 2, 60)


@dataclass(frozen=True)
class TimeShiftReport:
    by_shift_minutes: dict[int, "ConsistencyReport"]

    @property
    def best_shift_minutes(self) -> int:
        """The shift minimizing median absolute deviation."""
        return min(self.by_shift_minutes, key=lambda m: self.by_shift_minutes[m].median_abs_diff)


def load_dukascopy_close(
    session: Session, instrument: str, start: pd.Timestamp, end: pd.Timestamp
) -> pd.Series:
    """Bid close prices from any non-CSV (i.e. Dukascopy) M1 source in
    `[start, end)`, indexed by UTC ts.
    """
    rows = session.execute(
        select(Candle.ts, Candle.close_bid).where(
            Candle.instrument == instrument,
            Candle.timeframe == TIMEFRAME_M1,
            Candle.source != CSV_SOURCE,
            Candle.ts >= start.to_pydatetime(),
            Candle.ts < end.to_pydatetime(),
        )
    ).all()
    df = pd.DataFrame(rows, columns=["ts", "close_bid"]).set_index("ts")
    return df["close_bid"].astype(float)


def compare_closes(csv_close: pd.Series, dukascopy_close: pd.Series) -> ConsistencyReport:
    common = csv_close.index.intersection(dukascopy_close.index)
    if len(common) == 0:
        raise ValueError("no overlapping minute-level timestamps between the two sources")

    signed_diff = csv_close.loc[common] - dukascopy_close.loc[common]
    diff = signed_diff.abs()
    pct_diff = diff / dukascopy_close.loc[common].abs()

    return ConsistencyReport(
        compared_bars=len(common),
        mean_signed_diff=float(signed_diff.mean()),
        mean_abs_diff=float(diff.mean()),
        median_abs_diff=float(diff.median()),
        p95_abs_diff=float(diff.quantile(0.95)),
        max_abs_diff=float(diff.max()),
        mean_pct_diff=float(pct_diff.mean()),
    )


def shifted(series: pd.Series, minutes: int) -> pd.Series:
    out = series.copy()
    out.index = out.index + pd.Timedelta(minutes=minutes)
    return out


def best_time_shift(
    csv_close: pd.Series,
    dukascopy_close: pd.Series,
    shifts_minutes: tuple[int, ...] = TIME_SHIFTS_MINUTES,
) -> TimeShiftReport:
    """Compare at each candidate shift (minutes added to the CSV timestamps)
    to detect a timezone/alignment bug: the correct shift should be 0.
    """
    by_shift = {}
    for m in shifts_minutes:
        try:
            by_shift[m] = compare_closes(shifted(csv_close, m), dukascopy_close)
        except ValueError:
            continue
    if not by_shift:
        raise ValueError("no overlapping minute-level timestamps at any tested shift")
    return TimeShiftReport(by_shift_minutes=by_shift)


def load_directory_closes(
    session: Session, instrument: str, directory: Path
) -> tuple[pd.Series, pd.Series]:
    """CSV and Dukascopy M1 close series over the CSV directory's date range."""
    paths = sorted(directory.glob("*.zip"))
    if not paths:
        raise ValueError(f"no .zip files found in {directory}")

    csv_close = pd.concat([read_histdata_zip(p)["close"] for p in paths]).sort_index()
    # Adjacent monthly files can each include the boundary minute; keep
    # one value per timestamp rather than silently duplicating rows.
    csv_close = csv_close[~csv_close.index.duplicated(keep="first")]
    start, end = csv_close.index.min(), csv_close.index.max() + pd.Timedelta(minutes=1)
    dukascopy_close = load_dukascopy_close(session, instrument, start, end)
    return csv_close, dukascopy_close


def compare_directory_to_dukascopy(
    session: Session, instrument: str, directory: Path
) -> ConsistencyReport:
    csv_close, dukascopy_close = load_directory_closes(session, instrument, directory)
    return compare_closes(csv_close, dukascopy_close)


def best_time_shift_for_directory(
    session: Session, instrument: str, directory: Path
) -> TimeShiftReport:
    csv_close, dukascopy_close = load_directory_closes(session, instrument, directory)
    return best_time_shift(csv_close, dukascopy_close)
