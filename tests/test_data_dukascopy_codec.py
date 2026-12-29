from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from pulse.marketdata.dukascopy_codec import DecodeError, decode_day
from tests.support.bi5 import OHLC, make_bi5

DAY = date(2024, 1, 2)
DECIMALS = 3


def _bars() -> list[OHLC]:
    return [
        OHLC(second_of_day=0, open=2062.100, high=2063.500, low=2061.900, close=2063.000),
        OHLC(second_of_day=60, open=2063.000, high=2064.200, low=2062.800, close=2063.900),
        OHLC(second_of_day=120, open=2063.900, high=2064.000, low=2063.100, close=2063.400),
    ]


def test_decodes_real_dukascopy_field_order():
    raw = make_bi5(_bars(), DECIMALS, field_order="OCLH")
    decoded = decode_day(raw, DAY, DECIMALS)

    assert len(decoded) == 3
    first = decoded[0]
    assert first.ts == datetime(2024, 1, 2, 0, 0, tzinfo=UTC)
    assert first.open == Decimal("2062.100")
    assert first.high == Decimal("2063.500")
    assert first.low == Decimal("2061.900")
    assert first.close == Decimal("2063.000")


def test_falls_back_to_ohlc_order_when_oclh_violates_invariant():
    raw = make_bi5(_bars(), DECIMALS, field_order="OHLC")
    decoded = decode_day(raw, DAY, DECIMALS)

    assert len(decoded) == 3
    assert decoded[0].high == Decimal("2063.500")
    assert decoded[0].close == Decimal("2063.000")


def test_empty_bytes_means_no_data():
    assert decode_day(b"", DAY, DECIMALS) == []


def test_malformed_body_raises():
    import lzma

    raw = lzma.compress(b"\x00" * 7, format=lzma.FORMAT_ALONE)  # not a multiple of the record size
    with pytest.raises(DecodeError):
        decode_day(raw, DAY, DECIMALS)
