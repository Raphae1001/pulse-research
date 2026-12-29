"""HTTP access to Dukascopy's free historical candle feed.

`datafeed.dukascopy.com` has no authentication and no documented rate
budget; we throttle ourselves (`DEFAULT_DELAY_SECONDS` between requests,
exponential backoff on 429/5xx) rather than find its limit by trial and
error, and we never send credentials of any kind to it.
"""

import logging
import time
from datetime import date
from typing import Literal

import httpx

log = logging.getLogger("pulse.marketdata.dukascopy")

BASE_URL = "https://datafeed.dukascopy.com/datafeed"

DEFAULT_DELAY_SECONDS = 2.0
MAX_RETRIES = 5
BACKOFF_BASE_SECONDS = 5.0

Side = Literal["BID", "ASK"]


class DukascopyError(RuntimeError):
    pass


class RateLimited(DukascopyError):
    """Every attempt for this request was met with HTTP 429.

    Distinguished from other `DukascopyError`s so a caller can react to
    rate-limiting specifically (e.g. pause and retry the same day) rather
    than treating it the same as a genuine failure (bad response, decode
    error).
    """


def build_url(instrument: str, day: date, side: Side) -> str:
    # Dukascopy's path uses a zero-indexed month (January == "00").
    path = f"{instrument}/{day.year}/{day.month - 1:02d}/{day.day:02d}"
    return f"{BASE_URL}/{path}/{side}_candles_min_1.bi5"


def fetch_day(
    client: httpx.Client,
    instrument: str,
    day: date,
    side: Side,
    *,
    max_retries: int = MAX_RETRIES,
) -> bytes:
    """Return the raw (still LZMA-compressed) bytes for one day and side.

    An absent trading day (weekend, holiday, before the instrument's
    history starts) comes back as a 404 and is reported as `b""`, same as
    an explicit empty-body response — both mean "no candles that day".
    """
    url = build_url(instrument, day, side)
    last_error: Exception | None = None
    last_was_429 = False

    for attempt in range(max_retries):
        if attempt:
            wait = BACKOFF_BASE_SECONDS * (2 ** (attempt - 1))
            log.warning("retry %d/%d for %s in %.0fs", attempt, max_retries, url, wait)
            time.sleep(wait)

        try:
            response = client.get(url)
        except httpx.TransportError as exc:
            last_error = exc
            last_was_429 = False
            continue

        if response.status_code == 404:
            return b""
        if response.status_code == 429:
            last_error = DukascopyError(f"429 from {url}")
            last_was_429 = True
            continue
        if response.status_code >= 500:
            last_error = DukascopyError(f"{response.status_code} from {url}")
            last_was_429 = False
            continue
        response.raise_for_status()
        return response.content

    if last_was_429:
        raise RateLimited(f"rate-limited on {url} after {max_retries} attempt(s)") from last_error
    raise DukascopyError(f"giving up on {url} after {max_retries} attempts") from last_error
