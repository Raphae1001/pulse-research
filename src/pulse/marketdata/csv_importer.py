"""Imports histdata.com's free M1 CSV export (bid-only) into `candles`.

Complements `pulse.marketdata.importer` (Dukascopy): same target table,
same idempotent `ON CONFLICT DO NOTHING` insert on (instrument,
timeframe, ts) -- so re-running a file, or importing a month that
overlaps an already-Dukascopy-covered range, is always safe and never
overwrites a Dukascopy row -- but a whole year/month zip file at a time
instead of one day, and bid-only since that's all the free export
provides: ask/spread are left `NULL` ("not observed"), never guessed at
or synthesized from a configured default (that happens downstream, in
`pulse.strategy.costs.effective_spread`, which already treats `None`
as "fall back to the configured default").

Timezone: histdata.com's FAQ *claims* the data is "Eastern Standard Time
(EST) time-zone WITHOUT Day Light Savings adjustments" -- a constant
UTC-5 offset year-round. A direct cross-check against Dukascopy on the
XAUUSD July-October 2026 overlap (see
`docs/xauusd_pre_backtest_verification.md`) showed that claim is wrong
in practice for this instrument: a fixed +5h offset left every bar
exactly 1 hour late relative to true UTC throughout that window, which
is entirely inside US Daylight Saving Time -- i.e. the files are
actually timestamped in real US Eastern local time (EST in winter, EDT
in summer), not constant EST. We therefore localize with the real
`America/New_York` calendar (which already encodes the correct
historical US DST transition dates) instead of a fixed offset.
"""

import io
import zipfile
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from pulse.db.models import Candle
from pulse.marketdata.importer import TIMEFRAME_M1
from pulse.timeutil import utcnow

SOURCE = "histdata_csv"
SOURCE_VERSION = "histdata_ascii_m1_v1"

# Postgres caps a single statement at 65535 bound parameters; a Candle row
# has 15 columns, so this stays comfortably under that with room to spare.
_INSERT_BATCH_SIZE = 2000

# histdata.com's files are timestamped in real US Eastern local time (see
# the module docstring) -- not the constant EST their FAQ describes.
HISTDATA_TZ = ZoneInfo("America/New_York")


def _parse_csv_text(text: str) -> pd.DataFrame:
    df = pd.read_csv(
        io.StringIO(text),
        sep=";",
        header=None,
        names=["ts_local", "open", "high", "low", "close", "volume"],
    )
    ts_local = pd.to_datetime(df["ts_local"], format="%Y%m%d %H%M%S")
    df = df.drop(columns=["ts_local"])
    # M1 data only ever runs forward in a file, so an ambiguous
    # fall-back-DST hour is resolved from the surrounding sequence; a
    # nonexistent spring-forward hour (the market is still quoting, the
    # wall clock just skips it) is folded onto the following real hour.
    df.index = ts_local.dt.tz_localize(
        HISTDATA_TZ, ambiguous="infer", nonexistent="shift_forward"
    ).dt.tz_convert("UTC")
    df.index.name = "ts"
    return df


def read_histdata_zip(path: Path) -> pd.DataFrame:
    """Read a histdata.com `HISTDATA_COM_ASCII_<PAIR>_M1_<period>.zip`
    into a UTC-indexed DataFrame with columns open/high/low/close/volume
    (bid prices, per histdata.com's own documentation).
    """
    with zipfile.ZipFile(path) as zf:
        csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if len(csv_names) != 1:
            raise ValueError(f"expected exactly one .csv inside {path}, found {csv_names}")
        with zf.open(csv_names[0]) as f:
            text = f.read().decode("utf-8")
    return _parse_csv_text(text)


def import_dataframe(session: Session, instrument: str, df: pd.DataFrame) -> int:
    """Insert `df` (as from `read_histdata_zip`) as bid-only M1 candles.
    Returns how many rows were in the batch (not how many were
    genuinely new -- conflicts are silently skipped, same as the
    Dukascopy importer's immutability guarantee).
    """
    if df.empty:
        return 0
    now = utcnow()
    rows = [
        {
            "instrument": instrument,
            "timeframe": TIMEFRAME_M1,
            "ts": ts.to_pydatetime(),
            "open_bid": Decimal(str(round(float(row["open"]), 5))),
            "high_bid": Decimal(str(round(float(row["high"]), 5))),
            "low_bid": Decimal(str(round(float(row["low"]), 5))),
            "close_bid": Decimal(str(round(float(row["close"]), 5))),
            "open_ask": None,
            "high_ask": None,
            "low_ask": None,
            "close_ask": None,
            "volume": Decimal(str(round(float(row["volume"]), 6))),
            "spread": None,
            "source": SOURCE,
            "source_version": SOURCE_VERSION,
            "ingested_at": now,
        }
        for ts, row in df.iterrows()
    ]
    for i in range(0, len(rows), _INSERT_BATCH_SIZE):
        batch = rows[i : i + _INSERT_BATCH_SIZE]
        stmt = insert(Candle).values(batch)
        stmt = stmt.on_conflict_do_nothing(
            index_elements=[Candle.instrument, Candle.timeframe, Candle.ts]
        )
        session.execute(stmt)
    session.commit()
    return len(rows)


def import_file(session: Session, instrument: str, path: Path) -> int:
    return import_dataframe(session, instrument, read_histdata_zip(path))


def import_directory(session: Session, instrument: str, directory: Path) -> dict[str, int]:
    """Import every `*.zip` in `directory`, in filename order. Safe to
    re-run: already-present (instrument, M1, ts) rows are no-ops.
    """
    return {
        path.name: import_file(session, instrument, path)
        for path in sorted(directory.glob("*.zip"))
    }
