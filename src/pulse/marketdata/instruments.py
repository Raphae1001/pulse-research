"""Instrument registry.

Adding a new instrument (such as Nasdaq-100 or WTI) means adding an entry here,
not changing the schema or the import/aggregation code.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class InstrumentSpec:
    symbol: str
    """Our symbol, also used as the Dukascopy datafeed path segment."""

    decimals: int
    """Decimal places of a quoted price, used only to sanity-check decoded data."""

    first_available: str
    """Earliest UTC date (YYYY-MM-DD) Dukascopy has candles for, as documented by them."""


INSTRUMENTS: dict[str, InstrumentSpec] = {
    "XAUUSD": InstrumentSpec(symbol="XAUUSD", decimals=3, first_available="2003-05-05"),
}


def get_instrument(symbol: str) -> InstrumentSpec:
    try:
        return INSTRUMENTS[symbol]
    except KeyError:
        raise ValueError(f"unknown instrument {symbol!r}; add it to INSTRUMENTS first") from None
