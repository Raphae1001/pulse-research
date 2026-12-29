"""Command-line entry points for historical data import.

    uv run python -m pulse.marketdata.cli import --instrument XAUUSD \\
        --start 2019-01-01 --end 2026-11-04
    uv run python -m pulse.marketdata.cli aggregate --instrument XAUUSD \\
        --start 2019-01-01 --end 2026-11-04
    uv run python -m pulse.marketdata.cli quality-report --instrument XAUUSD \\
        --start 2019-01-01 --end 2026-11-04
    uv run python -m pulse.marketdata.cli list-errors --instrument XAUUSD \\
        --start 2019-01-01 --end 2026-11-04

    # histdata.com free CSV import (bid-only, see csv_importer.py), for
    # ranges where the Dukascopy HTTP feed is too slow to rely on.
    uv run python -m pulse.marketdata.cli import-csv --instrument XAUUSD \\
        --source-dir data/raw/histdata/XAUUSD
    uv run python -m pulse.marketdata.cli consistency-check --instrument XAUUSD \\
        --source-dir data/raw/histdata/XAUUSD_overlap
"""

import argparse
import functools
import logging
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx

from pulse.config import get_settings
from pulse.db.session import get_sessionmaker
from pulse.marketdata import (
    aggregate,
    consistency,
    csv_importer,
    dukascopy_client,
    importer,
    macro_calendar,
    quality,
    yahoo_importer,
)
from pulse.marketdata.dukascopy_codec import decode_day
from pulse.marketdata.instruments import get_instrument

USER_AGENT = "pulse-data-importer/0.1 (personal research tool; no credentials sent)"

# Policy for a real HTTP backfill, refined after a diagnostic (2026-11-05):
# the legacy datafeed.dukascopy.com endpoint shows no AWS WAF markers
# (`x-amzn-waf-action`) and its 503/timeout rate was statistically similar
# with or without dukascopy-node-style headers (real browser UA + Referer)
# -- unlike dukascopy-node's newer jetta.dukascopy.com JSON API, which *is*
# WAF-gated and does reject generic clients. We deliberately did not adopt
# a spoofed browser User-Agent/Referer: it showed no measurable benefit
# here, and impersonating a browser is bot-check-style evasion we avoid on
# principle. So this endpoint's failures look like genuine, roughly
# random backend flakiness (nginx 503s, connection timeouts), not a block
# tied to headers or time of day -- hence a short pause-and-retry for most
# failures, reserving a long pause for the one signal that IS a deliberate
# "slow down" (429).
RATE_LIMIT_PAUSE_SECONDS = 30 * 60  # 429: the server is explicitly asking us to back off
FETCH_FAILURE_PAUSE_SECONDS = 2 * 60  # 503/5xx/timeout: likely just transient
MAX_SAME_DAY_RETRIES = 3  # for non-429 failures only; 429 retries until the stall limit
MAX_STALL_SECONDS = 6 * 60 * 60


class BackfillAborted(RuntimeError):
    pass


def _make_backfill_handlers() -> tuple[Callable[[date, Exception], bool], Callable[[date], None]]:
    """Build the paired (on_fetch_failure, on_day_imported) callbacks.

    Tracks how long it's been since any day was actually imported (not
    just skipped or given up on) to drive the stall-abort, and how many
    times the *current* day has failed to decide whether a non-429
    failure should keep retrying or give up on that one day.
    """
    state = {"last_progress": datetime.now(UTC), "day": None, "attempts": 0}

    def _utc_now() -> str:
        return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")

    def on_fetch_failure(day: date, exc: Exception) -> bool:
        stalled_for = datetime.now(UTC) - state["last_progress"]
        if stalled_for >= timedelta(seconds=MAX_STALL_SECONDS):
            raise BackfillAborted(
                f"no day has gone through in over {MAX_STALL_SECONDS // 3600}h "
                f"(stuck on {day}: {exc}); stopping cleanly. Re-run the same "
                "command later -- it will resume where it left off."
            )

        if state["day"] != day:
            state["day"] = day
            state["attempts"] = 0
        state["attempts"] += 1

        is_rate_limited = isinstance(exc, dukascopy_client.RateLimited)
        if not is_rate_limited and state["attempts"] > MAX_SAME_DAY_RETRIES:
            print(
                f"[{_utc_now()}] Giving up on {day} after {MAX_SAME_DAY_RETRIES} "
                f"attempts ({exc}); moving on.",
                flush=True,
            )
            return True  # give up on this day, move to the next

        pause_seconds = RATE_LIMIT_PAUSE_SECONDS if is_rate_limited else FETCH_FAILURE_PAUSE_SECONDS
        attempt_note = (
            f"attempt {state['attempts']}"
            if is_rate_limited
            else f"attempt {state['attempts']}/{MAX_SAME_DAY_RETRIES}"
        )
        print(
            f"[{_utc_now()}] Request failed on {day} ({exc}): pausing "
            f"{pause_seconds // 60} min before retrying ({attempt_note}).",
            flush=True,
        )
        time.sleep(pause_seconds)
        return False

    def on_day_imported(_day: date) -> None:
        state["last_progress"] = datetime.now(UTC)
        state["day"] = None
        state["attempts"] = 0

    return on_fetch_failure, on_day_imported


# Plausible XAUUSD price range across the whole history we'd ever import
# (2003-today), used only as a sanity check on decoded probe data -- a
# price outside this is a strong sign the decode scale/divisor is wrong,
# not that gold actually moved there.
_PLAUSIBLE_XAUUSD_RANGE = (200, 5000)


def _date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC).date()


def _add_range_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--instrument", default="XAUUSD")
    parser.add_argument("--start", type=_date, required=True)
    parser.add_argument("--end", type=_date, required=True)


def cmd_import(args: argparse.Namespace) -> None:
    client = httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=30.0)
    # One shot per request here, deliberately: any failure (429, 5xx,
    # timeout) is handled by the pause-and-retry policy below rather
    # than an internal backoff loop.
    fetch = functools.partial(dukascopy_client.fetch_day, max_retries=1)
    on_fetch_failure, on_day_imported = _make_backfill_handlers()

    with get_sessionmaker()() as session, client:
        try:
            summary = importer.import_range(
                session,
                client,
                args.instrument,
                args.start,
                args.end,
                delay_seconds=args.delay_seconds,
                fetch=fetch,
                skip_saturdays=args.skip_saturdays,
                reverse=args.reverse,
                on_fetch_failure=on_fetch_failure,
                on_day_imported=on_day_imported,
            )
        except BackfillAborted as exc:
            print(f"Stopping: {exc}")
            raise SystemExit(1) from exc
    print(summary)


def cmd_list_errors(args: argparse.Namespace) -> None:
    with get_sessionmaker()() as session:
        rows = importer.list_error_days(session, args.instrument, args.start, args.end)
    if not rows:
        print("No error days in this range.")
        return
    for row in rows:
        print(f"{row.trading_day}  {row.error}")
    print(f"{len(rows)} error day(s) total.")


def cmd_import_csv(args: argparse.Namespace) -> None:
    with get_sessionmaker()() as session:
        results = csv_importer.import_directory(session, args.instrument, args.source_dir)
    if not results:
        print(f"No .zip files found in {args.source_dir}")
        return
    for name, count in results.items():
        print(f"{name}: {count} bar(s)")
    print(f"{sum(results.values())} bar(s) total across {len(results)} file(s).")


def cmd_consistency_check(args: argparse.Namespace) -> None:
    with get_sessionmaker()() as session:
        csv_close, dukascopy_close = consistency.load_directory_closes(
            session, args.instrument, args.source_dir
        )
        shift_report = consistency.best_time_shift(csv_close, dukascopy_close)

    best = shift_report.best_shift_minutes
    print("Deviation by tested time shift (minutes added to CSV timestamps):")
    for m in sorted(shift_report.by_shift_minutes):
        r = shift_report.by_shift_minutes[m]
        marker = "  <- best (lowest median)" if m == best else ""
        print(
            f"  shift={m:+4d}min  n={r.compared_bars:>7d}  "
            f"mean={r.mean_abs_diff:8.5f}  median={r.median_abs_diff:8.5f}  "
            f"p95={r.p95_abs_diff:8.5f}  max={r.max_abs_diff:8.5f}{marker}"
        )

    report = shift_report.by_shift_minutes[0]
    print()
    print(f"Compared {report.compared_bars} overlapping minute(s) at shift=0.")
    print(f"Mean signed diff (CSV - Dukascopy): {report.mean_signed_diff:+.5f}")
    print(f"Mean |diff|:   {report.mean_abs_diff:.5f}")
    print(f"Median |diff|: {report.median_abs_diff:.5f}")
    print(f"p95 |diff|:    {report.p95_abs_diff:.5f}")
    print(f"Max |diff|:    {report.max_abs_diff:.5f}")
    print(f"Mean % diff:   {report.mean_pct_diff * 100:.4f}%")
    print()
    print(f"Best time shift: {best:+d} minute(s)")
    gate_ok = best == 0 and report.median_abs_diff < 0.30
    print(f"Gate (best shift = 0 AND median < $0.30): {'PASS' if gate_ok else 'FAIL'}")


def cmd_import_macro_events(args: argparse.Namespace) -> None:
    with get_sessionmaker()() as session:
        fomc_count = macro_calendar.import_fomc_events(session)
        print(f"FOMC: {fomc_count} event(s)")

        settings = get_settings()
        if not settings.fred_api_key:
            print(
                "No PULSE_FRED_API_KEY set -- skipping NFP/CPI/PCE/GDP "
                "(free key: https://fred.stlouisfed.org/docs/api/api_key.html)"
            )
            return
        for event_type in sorted(macro_calendar.FRED_RELEASE_IDS):
            count = macro_calendar.import_fred_events(
                session, event_type,
                start=args.start, end=args.end, api_key=settings.fred_api_key,
            )
            print(f"{event_type}: {count} event(s)")


def cmd_import_yahoo_h1(args: argparse.Namespace) -> None:
    with get_sessionmaker()() as session:
        count = yahoo_importer.import_h1(
            session, args.instrument, args.symbol, args.start, args.end
        )
    print(f"{count} H1 bar(s) imported for {args.instrument} from Yahoo symbol {args.symbol}.")


def cmd_probe_day(args: argparse.Namespace) -> None:
    """Single, gentle, one-shot check of the HTTP feed on exactly one real
    day: one request at a time, no retries, stop immediately (no backoff
    loop) the moment either request is rate-limited or otherwise fails.
    Decodes the result so you can eyeball real prices before trusting the
    feed enough to run a multi-year backfill against it.
    """
    spec = get_instrument(args.instrument)

    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=30.0) as client:
        try:
            bid_raw = dukascopy_client.fetch_day(
                client, args.instrument, args.day, "BID", max_retries=1
            )
        except dukascopy_client.DukascopyError as exc:
            print(f"BID request failed: {exc}")
            print("Stopping now (no retry) -- wait at least 30 minutes before trying again.")
            return

        time.sleep(args.delay_seconds)

        try:
            ask_raw = dukascopy_client.fetch_day(
                client, args.instrument, args.day, "ASK", max_retries=1
            )
        except dukascopy_client.DukascopyError as exc:
            print(f"ASK request failed: {exc}")
            print("Stopping now (no retry) -- wait at least 30 minutes before trying again.")
            return

    bid_bars = decode_day(bid_raw, args.day, spec.decimals)
    ask_bars = decode_day(ask_raw, args.day, spec.decimals)
    print(f"{args.day}: {len(bid_bars)} BID bars, {len(ask_bars)} ASK bars decoded")

    if not bid_bars or not ask_bars:
        print("No data for this day on at least one side (weekend/holiday, or a real problem).")
        return

    lo, hi = _PLAUSIBLE_XAUUSD_RANGE
    bad = [b for b in bid_bars + ask_bars if not (lo <= b.close <= hi)]
    if bad:
        print(f"WARNING: {len(bad)} bars outside the plausible ${lo}-${hi} range -- check decoding")
    else:
        print(f"All close prices fall within the plausible ${lo}-${hi} range")

    bid_by_ts = {b.ts: b for b in bid_bars}
    ask_by_ts = {a.ts: a for a in ask_bars}
    for ts in (bid_bars[0].ts, bid_bars[-1].ts):
        if ts in bid_by_ts and ts in ask_by_ts:
            bid, ask = bid_by_ts[ts], ask_by_ts[ts]
            spread = ask.close - bid.close
            print(f"  {ts}: bid close {bid.close}, ask close {ask.close}, spread {spread}")


def cmd_aggregate(args: argparse.Namespace) -> None:
    with get_sessionmaker()() as session:
        counts = aggregate.aggregate_range(session, args.instrument, args.start, args.end)
    print(counts)


def cmd_quality_report(args: argparse.Namespace) -> None:
    with get_sessionmaker()() as session:
        report = quality.build_report(session, args.instrument, args.start, args.end)
    text = report.to_markdown()
    print(text)
    if args.out:
        args.out.write_text(text)


def cmd_missing_breakdown(args: argparse.Namespace) -> None:
    with get_sessionmaker()() as session:
        breakdown = quality.build_missing_breakdown(session, args.instrument, args.start, args.end)
    text = breakdown.to_markdown()
    print(text)
    if args.out:
        args.out.write_text(text)


def main() -> None:
    logging.basicConfig(level="INFO", format="%(asctime)s %(name)s %(message)s")
    # httpx logs the full request URL at INFO, including query params --
    # macro_calendar's FRED calls put the API key in the query string
    # (FRED's only auth method), so this would otherwise print a secret
    # to stdout/logs on every call.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    parser = argparse.ArgumentParser(prog="pulse.marketdata")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_import = subparsers.add_parser("import", help="Download and import M1 candles")
    _add_range_args(p_import)
    p_import.add_argument(
        "--delay-seconds", type=float, default=dukascopy_client.DEFAULT_DELAY_SECONDS
    )
    p_import.add_argument(
        "--skip-saturdays",
        action="store_true",
        help="Don't even request Saturdays (XAUUSD has no quotes then)",
    )
    p_import.add_argument(
        "--reverse",
        action="store_true",
        help="Walk from --end down to --start (most recent first) instead of oldest-first",
    )
    p_import.set_defaults(func=cmd_import)

    p_agg = subparsers.add_parser("aggregate", help="Derive M5/M15/H1/H4/D1 from M1")
    _add_range_args(p_agg)
    p_agg.set_defaults(func=cmd_aggregate)

    p_quality = subparsers.add_parser("quality-report", help="Print the M1 data-quality report")
    _add_range_args(p_quality)
    p_quality.add_argument("--out", type=Path, default=None)
    p_quality.set_defaults(func=cmd_quality_report)

    p_missing = subparsers.add_parser(
        "missing-breakdown", help="Ventilate missing M1 minutes by source/year/UTC-hour"
    )
    _add_range_args(p_missing)
    p_missing.add_argument("--out", type=Path, default=None)
    p_missing.set_defaults(func=cmd_missing_breakdown)

    p_list_errors = subparsers.add_parser(
        "list-errors",
        help="List days still marked 'error' (gave up after repeated fetch failures)",
    )
    _add_range_args(p_list_errors)
    p_list_errors.set_defaults(func=cmd_list_errors)

    p_import_csv = subparsers.add_parser(
        "import-csv",
        help="Import histdata.com's free bid-only M1 CSV export (see csv_importer.py)",
    )
    p_import_csv.add_argument("--instrument", default="XAUUSD")
    p_import_csv.add_argument("--source-dir", type=Path, required=True)
    p_import_csv.set_defaults(func=cmd_import_csv)

    p_consistency = subparsers.add_parser(
        "consistency-check",
        help="Compare a directory of histdata.com CSVs against already-imported Dukascopy candles",
    )
    p_consistency.add_argument("--instrument", default="XAUUSD")
    p_consistency.add_argument("--source-dir", type=Path, required=True)
    p_consistency.set_defaults(func=cmd_consistency_check)

    p_macro = subparsers.add_parser(
        "import-macro-events",
        help="Import FOMC/NFP/CPI/PCE/GDP event timestamps (pulse.marketdata.macro_calendar)",
    )
    _add_range_args(p_macro)
    p_macro.set_defaults(func=cmd_import_macro_events)

    p_yahoo = subparsers.add_parser(
        "import-yahoo-h1",
        help="Import native H1 OHLCV from Yahoo Finance (pulse.marketdata.yahoo_importer)",
    )
    p_yahoo.add_argument("--instrument", default="WTIUSD")
    p_yahoo.add_argument("--symbol", default="CL=F", help="Yahoo ticker, e.g. CL=F for WTI crude")
    p_yahoo.add_argument("--start", type=_date, required=True)
    p_yahoo.add_argument("--end", type=_date, required=True)
    p_yahoo.set_defaults(func=cmd_import_yahoo_h1)

    p_probe = subparsers.add_parser(
        "probe-day",
        help="One-shot, no-retry HTTP check of a single real day (safe to run before a backfill)",
    )
    p_probe.add_argument("--instrument", default="XAUUSD")
    p_probe.add_argument("--day", type=_date, required=True)
    p_probe.add_argument("--delay-seconds", type=float, default=4.0)
    p_probe.set_defaults(func=cmd_probe_day)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
