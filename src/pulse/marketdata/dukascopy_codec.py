"""Decoding of Dukascopy's `.bi5` per-day, per-minute candle files.

Each file is LZMA-compressed (legacy ".lzma"/`FORMAT_ALONE` stream, not `.xz`).
Decompressed, it is a sequence of fixed-size big-endian records, one per
minute that had at least one tick that day:

    uint32  seconds since the start of the UTC day
    int32   open   (price * 10**decimals)
    int32   close
    int32   low
    int32   high
    float32 volume

Note the field order is O, C, L, H, not the usual O, H, L, C — this is a
well-known Dukascopy quirk and the single easiest thing to get backwards.
Rather than trust that order blindly, `decode_day` verifies the OHLC
invariant (low <= open, close <= high) on the result and, if that fails for
more than a token fraction of rows, retries with the O, H, L, C order before
giving up — so a format change up or downstream fails loudly instead of
silently importing corrupted prices.
"""

import lzma
import struct
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

_RECORD = struct.Struct(">Iiiiif")

# Candidate (open, high, low, close) field orders within one decoded record,
# tried in this order. The first is Dukascopy's documented/observed layout.
_FIELD_ORDERS: tuple[tuple[int, int, int, int], ...] = (
    (0, 3, 2, 1),  # record fields are (open, close, low, high)
    (0, 1, 2, 3),  # fallback: (open, high, low, close)
)

# Fraction of rows allowed to violate the OHLC invariant before we consider
# a field order wrong rather than a rare upstream data glitch.
_INVARIANT_TOLERANCE = 0.01


class DecodeError(RuntimeError):
    pass


@dataclass(frozen=True)
class RawMinuteBar:
    ts: datetime
    """UTC start of the minute."""

    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


def _decompress(raw: bytes) -> bytes:
    if not raw:
        return b""
    try:
        return lzma.decompress(raw, format=lzma.FORMAT_ALONE)
    except lzma.LZMAError:
        return lzma.decompress(raw, format=lzma.FORMAT_AUTO)


def _invariant_violation_rate(
    records: list[tuple[int, int, int, int, int, float]], order: tuple[int, int, int, int]
) -> float:
    if not records:
        return 0.0
    o, h, low, c = order
    bad = sum(
        1
        for r in records
        if not (r[1 + low] <= r[1 + o] <= r[1 + h] and r[1 + low] <= r[1 + c] <= r[1 + h])
    )
    return bad / len(records)


def decode_day(raw: bytes, day: date, decimals: int) -> list[RawMinuteBar]:
    """Decode one day's `.bi5` bytes into UTC-minute bars.

    `raw` may be empty (no data that day, e.g. a weekend) — returns `[]`.
    """
    body = _decompress(raw)
    if not body:
        return []
    if len(body) % _RECORD.size != 0:
        raise DecodeError(f"{day}: {len(body)} bytes is not a multiple of {_RECORD.size}")

    records = [_RECORD.unpack_from(body, off) for off in range(0, len(body), _RECORD.size)]

    order = next(
        (o for o in _FIELD_ORDERS if _invariant_violation_rate(records, o) <= _INVARIANT_TOLERANCE),
        None,
    )
    if order is None:
        raise DecodeError(
            f"{day}: no known field order satisfies the OHLC invariant "
            f"(tried {_FIELD_ORDERS}); format may have changed"
        )
    o_idx, h_idx, l_idx, c_idx = order

    divisor = Decimal(10) ** decimals
    day_start = datetime.combine(day, datetime.min.time(), tzinfo=UTC)

    bars = []
    for seconds, *prices, volume in records:
        price = prices  # [field0, field1, field2, field3] positionally
        bars.append(
            RawMinuteBar(
                ts=day_start + timedelta(seconds=seconds // 60 * 60),
                open=Decimal(price[o_idx]) / divisor,
                high=Decimal(price[h_idx]) / divisor,
                low=Decimal(price[l_idx]) / divisor,
                close=Decimal(price[c_idx]) / divisor,
                volume=Decimal(str(volume)),
            )
        )
    return bars
