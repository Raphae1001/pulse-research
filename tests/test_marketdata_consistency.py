import zipfile
from datetime import UTC, datetime
from decimal import Decimal

import pandas as pd
import pytest
from sqlalchemy.dialects.postgresql import insert

from pulse.db.models import Candle
from pulse.marketdata.consistency import compare_closes, compare_directory_to_dukascopy
from pulse.timeutil import utcnow

INSTRUMENT = "XAUUSD"


def _insert_dukascopy_m1(session, ts: datetime, close_bid: str) -> None:
    session.execute(
        insert(Candle).values(
            instrument=INSTRUMENT,
            timeframe="M1",
            ts=ts,
            open_bid=Decimal(close_bid),
            high_bid=Decimal(close_bid),
            low_bid=Decimal(close_bid),
            close_bid=Decimal(close_bid),
            open_ask=Decimal(close_bid),
            high_ask=Decimal(close_bid),
            low_ask=Decimal(close_bid),
            close_ask=Decimal(close_bid),
            volume=Decimal("1"),
            spread=Decimal("0"),
            source="dukascopy",
            source_version="test",
            ingested_at=utcnow(),
        )
    )


def test_compare_closes_reports_the_average_deviation():
    idx = pd.DatetimeIndex([datetime(2024, 1, 1, 0, i, tzinfo=UTC) for i in range(3)])
    csv_close = pd.Series([100.0, 101.0, 102.0], index=idx)
    dukascopy_close = pd.Series([100.1, 100.9, 102.2], index=idx)

    report = compare_closes(csv_close, dukascopy_close)

    assert report.compared_bars == 3
    assert report.mean_abs_diff == pytest.approx((0.1 + 0.1 + 0.2) / 3)
    assert report.max_abs_diff == pytest.approx(0.2)
    assert report.mean_signed_diff == pytest.approx((-0.1 + 0.1 + -0.2) / 3)


def test_compare_closes_only_uses_the_overlapping_timestamps():
    csv_close = pd.Series(
        [1.0, 2.0],
        index=pd.DatetimeIndex(
            [datetime(2024, 1, 1, 0, 0, tzinfo=UTC), datetime(2024, 1, 1, 0, 5, tzinfo=UTC)]
        ),
    )
    dukascopy_close = pd.Series(
        [1.0],
        index=pd.DatetimeIndex([datetime(2024, 1, 1, 0, 0, tzinfo=UTC)]),
    )

    report = compare_closes(csv_close, dukascopy_close)
    assert report.compared_bars == 1


def test_compare_closes_raises_on_no_overlap():
    a = pd.Series([1.0], index=pd.DatetimeIndex([datetime(2024, 1, 1, tzinfo=UTC)]))
    b = pd.Series([1.0], index=pd.DatetimeIndex([datetime(2024, 1, 2, tzinfo=UTC)]))

    with pytest.raises(ValueError, match="no overlapping"):
        compare_closes(a, b)


def test_compare_directory_to_dukascopy_end_to_end(session, tmp_path):
    ts0 = datetime(2024, 1, 1, 23, 0, tzinfo=UTC)
    ts1 = datetime(2024, 1, 1, 23, 1, tzinfo=UTC)
    _insert_dukascopy_m1(session, ts0, "2064.235")
    _insert_dukascopy_m1(session, ts1, "2064.125")
    session.commit()

    csv_text = (
        "20240101 180000;2062.598000;2064.525000;2062.405000;2064.235000;0\n"
        "20240101 180100;2063.795000;2064.135000;2063.435000;2064.125000;0\n"
    )
    zip_path = tmp_path / "HISTDATA_COM_ASCII_XAUUSD_M1_2024.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("DAT.csv", csv_text)

    report = compare_directory_to_dukascopy(session, INSTRUMENT, tmp_path)

    assert report.compared_bars == 2
    assert report.mean_abs_diff == pytest.approx(0.0)  # same close prices, exact match


def test_compare_directory_to_dukascopy_raises_with_no_zip_files(session, tmp_path):
    with pytest.raises(ValueError, match="no .zip files"):
        compare_directory_to_dukascopy(session, INSTRUMENT, tmp_path)


def test_compare_directory_to_dukascopy_dedupes_a_boundary_minute_shared_by_two_files(
    session, tmp_path
):
    """Two adjacent monthly CSVs sometimes both include the same boundary
    minute (observed on the real October/September files) -- that must
    not silently double-count the timestamp.
    """
    ts0 = datetime(2024, 1, 1, 23, 0, tzinfo=UTC)
    _insert_dukascopy_m1(session, ts0, "2064.235")
    session.commit()

    row = "20240101 180000;2062.598000;2064.525000;2062.405000;2064.235000;0\n"
    with zipfile.ZipFile(tmp_path / "month_a.zip", "w") as zf:
        zf.writestr("DAT.csv", row)
    with zipfile.ZipFile(tmp_path / "month_b.zip", "w") as zf:
        zf.writestr("DAT.csv", row)

    report = compare_directory_to_dukascopy(session, INSTRUMENT, tmp_path)

    assert report.compared_bars == 1  # not 2
