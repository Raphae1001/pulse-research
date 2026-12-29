"""Builds synthetic `.bi5` bytes for tests, so decoding is verified without
ever hitting the real Dukascopy feed."""

import lzma
import struct
from dataclasses import dataclass

_RECORD = struct.Struct(">Iiiiif")


@dataclass(frozen=True)
class OHLC:
    second_of_day: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 1.0


def make_bi5(bars: list[OHLC], decimals: int, *, field_order: str = "OCLH") -> bytes:
    """`field_order` is the byte layout to encode: "OCLH" (Dukascopy's real,
    documented layout) or "OHLC" (the fallback layout `decode_day` also
    tries), so tests can exercise both detection paths."""
    divisor = 10**decimals
    packed = b""
    for bar in bars:
        raw = {
            "O": round(bar.open * divisor),
            "H": round(bar.high * divisor),
            "L": round(bar.low * divisor),
            "C": round(bar.close * divisor),
        }
        fields = [raw[letter] for letter in field_order]
        packed += _RECORD.pack(bar.second_of_day, *fields, bar.volume)
    return lzma.compress(packed, format=lzma.FORMAT_ALONE)
