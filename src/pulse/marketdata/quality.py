"""Data-quality report on imported M1 candles.

Reports, over `[start, end]` (inclusive UTC days):
- the percentage of UTC minutes missing a bar, excluding weekends;
- the longest gaps (consecutive missing minutes), excluding weekends;
- the median bid/ask spread per UTC hour-of-day, and what share of present
  bars even have an observed spread (a bid-only CSV source, see
  `csv_importer.py`, has none -- excluded from the median, not treated
  as a zero spread).

"Weekend" here means Saturday and Sunday by UTC calendar date. Real forex
trading hours actually close Friday evening and reopen Sunday evening UTC,
so a few hours around that boundary will show up as "missing" even though
the market was legitimately shut — a known, documented simplification
rather than a data defect.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from pulse.db.models import Candle
from pulse.marketdata.csv_importer import SOURCE as CSV_SOURCE
from pulse.marketdata.importer import TIMEFRAME_M1

WEEKEND_ISOWEEKDAYS = (6, 7)  # Saturday, Sunday


@dataclass
class SourceYearBreakdown:
    year: int
    expected: int
    present_dukascopy: int
    present_csv: int
    missing: int

    @property
    def missing_pct(self) -> float:
        return (self.missing / self.expected * 100) if self.expected else 0.0


@dataclass
class MissingBreakdown:
    by_year: list[SourceYearBreakdown]
    missing_pct_by_utc_hour: dict[int, float]

    def to_markdown(self) -> str:
        lines = [
            "## Missing minutes by year and source",
            "",
            "| year | expected | dukascopy | csv | missing | missing % |",
            "|---|---|---|---|---|---|",
        ]
        for row in self.by_year:
            lines.append(
                f"| {row.year} | {row.expected:,} | {row.present_dukascopy:,} | "
                f"{row.present_csv:,} | {row.missing:,} | {row.missing_pct:.3f}% |"
            )
        lines += ["", "## Missing % by UTC hour", "", "| hour | missing % |", "|---|---|"]
        for hour in sorted(self.missing_pct_by_utc_hour):
            lines.append(f"| {hour:02d} | {self.missing_pct_by_utc_hour[hour]:.3f}% |")
        return "\n".join(lines) + "\n"


def build_missing_breakdown(
    session: Session, instrument: str, start: date, end: date
) -> MissingBreakdown:
    """Ventilates the missing-minutes figure from `build_report` by
    (year x source-that-covers-it) and by UTC hour-of-day, so a reviewer
    can see whether the gap is concentrated in one era/source or spread
    evenly (expected, from legitimate weekend-boundary hours).
    """
    start_ts = datetime.combine(start, datetime.min.time())
    end_ts = datetime.combine(end + timedelta(days=1), datetime.min.time())

    rows = session.execute(
        select(Candle.ts, Candle.source)
        .where(
            Candle.instrument == instrument,
            Candle.timeframe == TIMEFRAME_M1,
            Candle.ts >= start_ts,
            Candle.ts < end_ts,
        )
        .order_by(Candle.ts)
    ).all()

    present_ts = pd.DatetimeIndex([r[0] for r in rows], tz="UTC")
    source_by_ts = pd.Series([r[1] for r in rows], index=present_ts)

    expected = pd.date_range(start_ts, end_ts, freq="1min", tz="UTC", inclusive="left")
    expected = expected[~expected.isocalendar().day.isin(WEEKEND_ISOWEEKDAYS)]
    missing = expected.difference(present_ts)

    by_year: list[SourceYearBreakdown] = []
    for year in sorted(expected.year.unique()):
        exp_year = expected[expected.year == year]
        present_year_sources = source_by_ts[source_by_ts.index.year == year]
        missing_year = missing[missing.year == year]
        by_year.append(
            SourceYearBreakdown(
                year=int(year),
                expected=len(exp_year),
                present_dukascopy=int((present_year_sources != CSV_SOURCE).sum()),
                present_csv=int((present_year_sources == CSV_SOURCE).sum()),
                missing=len(missing_year),
            )
        )

    missing_by_hour = missing.hour.value_counts()
    expected_by_hour = expected.hour.value_counts()
    missing_pct_by_hour = {
        int(h): float(missing_by_hour.get(h, 0) / expected_by_hour[h] * 100)
        for h in sorted(expected_by_hour.index)
    }

    return MissingBreakdown(by_year=by_year, missing_pct_by_utc_hour=missing_pct_by_hour)


@dataclass
class Gap:
    start: datetime
    end: datetime
    minutes: int


@dataclass
class QualityReport:
    instrument: str
    start: date
    end: date
    expected_minutes: int
    present_minutes: int
    missing_pct: float
    longest_gaps: list[Gap]
    spread_observed_pct: float
    median_spread_by_utc_hour: dict[int, float]

    def to_markdown(self) -> str:
        lines = [
            f"# Quality report — {self.instrument} ({self.start} to {self.end})",
            "",
            f"- Expected minutes (weekdays only): {self.expected_minutes:,}",
            f"- Present minutes: {self.present_minutes:,}",
            f"- Missing: {self.missing_pct:.3f}%",
            f"- Spread observed: {self.spread_observed_pct:.1f}% of present bars "
            "(the rest are bid-only CSV-sourced, no ask)",
            "",
            "## Longest gaps",
            "",
        ]
        if self.longest_gaps:
            lines.append("| start (UTC) | end (UTC) | minutes |")
            lines.append("|---|---|---|")
            for gap in self.longest_gaps:
                lines.append(f"| {gap.start} | {gap.end} | {gap.minutes} |")
        else:
            lines.append("No gaps.")

        lines += ["", "## Median spread by UTC hour", "", "| hour | median spread |", "|---|---|"]
        for hour in sorted(self.median_spread_by_utc_hour):
            lines.append(f"| {hour:02d} | {self.median_spread_by_utc_hour[hour]:.5f} |")

        return "\n".join(lines) + "\n"


def _consecutive_gaps(missing: pd.DatetimeIndex, *, top_n: int) -> list[Gap]:
    if missing.empty:
        return []
    deltas = missing.to_series().diff().dt.total_seconds().fillna(61)
    run_id = (deltas != 60).cumsum()
    gaps = []
    for _, run in missing.to_series().groupby(run_id):
        start = run.iloc[0].to_pydatetime()
        end = run.iloc[-1].to_pydatetime()
        gaps.append(Gap(start=start, end=end, minutes=len(run)))
    gaps.sort(key=lambda g: g.minutes, reverse=True)
    return gaps[:top_n]


def build_report(
    session: Session, instrument: str, start: date, end: date, *, top_gaps: int = 10
) -> QualityReport:
    start_ts = datetime.combine(start, datetime.min.time())
    end_ts = datetime.combine(end + timedelta(days=1), datetime.min.time())

    rows = session.execute(
        select(Candle.ts, Candle.spread)
        .where(
            Candle.instrument == instrument,
            Candle.timeframe == TIMEFRAME_M1,
            Candle.ts >= start_ts,
            Candle.ts < end_ts,
        )
        .order_by(Candle.ts)
    ).all()

    present = pd.DatetimeIndex([r[0] for r in rows], tz="UTC")
    # A bid-only (CSV) bar has spread=None -- "not observed", excluded
    # from the median rather than treated as a zero spread.
    observed = [(ts, float(spread)) for ts, spread in rows if spread is not None]
    spreads = pd.Series([v for _, v in observed], index=pd.DatetimeIndex([t for t, _ in observed]))

    expected = pd.date_range(start_ts, end_ts, freq="1min", tz="UTC", inclusive="left")
    expected = expected[~expected.isocalendar().day.isin(WEEKEND_ISOWEEKDAYS)]

    missing = expected.difference(present)

    median_by_hour = (
        spreads.groupby(spreads.index.hour).median().round(5).to_dict() if not spreads.empty else {}
    )

    expected_count = len(expected)
    present_count = expected_count - len(missing)
    missing_pct = (len(missing) / expected_count * 100) if expected_count else 0.0
    spread_observed_pct = (len(spreads) / present_count * 100) if present_count else 0.0

    return QualityReport(
        instrument=instrument,
        start=start,
        end=end,
        expected_minutes=expected_count,
        present_minutes=present_count,
        missing_pct=missing_pct,
        longest_gaps=_consecutive_gaps(missing, top_n=top_gaps),
        spread_observed_pct=spread_observed_pct,
        median_spread_by_utc_hour={int(h): float(v) for h, v in median_by_hour.items()},
    )
