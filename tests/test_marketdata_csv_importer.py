import zipfile
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from pulse.db.models import Candle
from pulse.marketdata.csv_importer import (
    _INSERT_BATCH_SIZE,
    SOURCE,
    import_dataframe,
    import_directory,
    import_file,
    read_histdata_zip,
)
from pulse.timeutil import utcnow

INSTRUMENT = "XAUUSD"

# Two bars, 18:00 and 18:01 local on 2024-01-01 -- winter, so real US
# Eastern time is EST (UTC-5) just like histdata.com's documented (but,
# per the module docstring, not actually followed in summer) timezone.
_CSV_TEXT = (
    "20240101 180000;2062.598000;2064.525000;2062.405000;2064.235000;0\n"
    "20240101 180100;2063.795000;2064.135000;2063.435000;2064.125000;0\n"
)

# Same two bars, but in July -- real US Eastern time is EDT (UTC-4) here,
# one hour different from the constant-EST assumption the old code used.
_CSV_TEXT_SUMMER = (
    "20240715 180000;2062.598000;2064.525000;2062.405000;2064.235000;0\n"
    "20240715 180100;2063.795000;2064.135000;2063.435000;2064.125000;0\n"
)


def _write_fixture_zip(path: Path, csv_text: str = _CSV_TEXT, csv_name: str = "DAT.csv") -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(csv_name, csv_text)
    return path


def test_read_histdata_zip_converts_winter_local_time_as_est_to_utc(tmp_path):
    path = _write_fixture_zip(tmp_path / "fixture.zip")

    df = read_histdata_zip(path)

    assert len(df) == 2
    assert df.index[0] == datetime(2024, 1, 1, 23, 0, tzinfo=UTC)  # 18:00 EST + 5h
    assert df.index[1] == datetime(2024, 1, 1, 23, 1, tzinfo=UTC)
    assert df["open"].iloc[0] == 2062.598
    assert df["close"].iloc[0] == 2064.235


def test_read_histdata_zip_converts_summer_local_time_as_edt_to_utc(tmp_path):
    """The actual fix under test: a July timestamp must land 4 hours
    ahead (EDT), not the old fixed 5 hours (EST) -- that 1-hour
    difference is exactly the bug `docs/xauusd_pre_backtest_verification.md`
    found against real Dukascopy data.
    """
    path = _write_fixture_zip(tmp_path / "fixture_summer.zip", csv_text=_CSV_TEXT_SUMMER)

    df = read_histdata_zip(path)

    assert df.index[0] == datetime(2024, 7, 15, 22, 0, tzinfo=UTC)  # 18:00 EDT + 4h
    assert df.index[1] == datetime(2024, 7, 15, 22, 1, tzinfo=UTC)


def test_read_histdata_zip_rejects_a_zip_without_exactly_one_csv(tmp_path):
    path = tmp_path / "bad.zip"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("a.csv", _CSV_TEXT)
        zf.writestr("b.csv", _CSV_TEXT)

    with pytest.raises(ValueError, match="exactly one"):
        read_histdata_zip(path)


def test_import_dataframe_stores_bid_only_with_null_ask_and_spread(session, tmp_path):
    df = read_histdata_zip(_write_fixture_zip(tmp_path / "fixture.zip"))

    count = import_dataframe(session, INSTRUMENT, df)
    assert count == 2

    rows = session.scalars(
        select(Candle).where(Candle.instrument == INSTRUMENT, Candle.source == SOURCE)
    ).all()
    assert len(rows) == 2
    for row in rows:
        assert row.close_ask is None
        assert row.spread is None
        assert row.open_bid is not None


def test_import_dataframe_never_overwrites_an_existing_dukascopy_row(session, tmp_path):
    ts = datetime(2024, 1, 1, 23, 0, tzinfo=UTC)
    session.execute(
        insert(Candle).values(
            instrument=INSTRUMENT,
            timeframe="M1",
            ts=ts,
            open_bid=Decimal("1.000"),
            high_bid=Decimal("1.000"),
            low_bid=Decimal("1.000"),
            close_bid=Decimal("1.000"),
            open_ask=Decimal("1.100"),
            high_ask=Decimal("1.100"),
            low_ask=Decimal("1.100"),
            close_ask=Decimal("1.100"),
            volume=Decimal("1"),
            spread=Decimal("0.100"),
            source="dukascopy",
            source_version="test",
            ingested_at=utcnow(),
        )
    )
    session.commit()

    df = read_histdata_zip(_write_fixture_zip(tmp_path / "fixture.zip"))
    import_dataframe(session, INSTRUMENT, df)

    row = session.get(Candle, {"instrument": INSTRUMENT, "timeframe": "M1", "ts": ts})
    assert row.source == "dukascopy"  # untouched, not overwritten by the CSV import
    assert row.close_ask == Decimal("1.100")


def test_import_dataframe_batches_inserts_past_the_postgres_parameter_limit(session):
    n = _INSERT_BATCH_SIZE + 500  # spans two batches
    idx = pd.date_range("2024-01-01", periods=n, freq="1min", tz=UTC)
    df = pd.DataFrame(
        {"open": 2000.0, "high": 2001.0, "low": 1999.0, "close": 2000.5, "volume": 0.0},
        index=idx,
    )

    count = import_dataframe(session, INSTRUMENT, df)

    assert count == n
    stored = session.scalar(
        select(Candle.ts).where(Candle.instrument == INSTRUMENT, Candle.source == SOURCE)
    )
    assert stored is not None


def test_import_file_and_import_directory(session, tmp_path):
    _write_fixture_zip(tmp_path / "HISTDATA_COM_ASCII_XAUUSD_M1_2024.zip")

    count = import_file(session, INSTRUMENT, tmp_path / "HISTDATA_COM_ASCII_XAUUSD_M1_2024.zip")
    assert count == 2

    results = import_directory(session, INSTRUMENT, tmp_path)
    assert results == {"HISTDATA_COM_ASCII_XAUUSD_M1_2024.zip": 2}
