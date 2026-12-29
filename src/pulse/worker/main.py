"""Background worker: APScheduler runs ingestion, strategies, paper tracking, ML jobs.

It schedules a heartbeat, the background collectors (news, Polymarket)
and their silence check (background only, no influence on signals), and
the live engine: polls Capital.com (primary, since 2026-11-15) or Yahoo
(fallback, "PAPER retardé") for XAUUSD/NSXUSD, generates signals,
risk-gates them, and paper-tracks every candidate (`pulse.live.engine`).
"""

import logging
from datetime import timedelta
from pathlib import Path

import httpx
from apscheduler.schedulers.blocking import BlockingScheduler

from pulse.backup import db_backup
from pulse.collectors import news, polymarket
from pulse.collectors.coverage import is_source_silent
from pulse.config import get_settings
from pulse.db.session import get_sessionmaker
from pulse.live.config import LIVE_INSTRUMENTS, RISK_LIMITS
from pulse.live.engine import run_live_cycle
from pulse.marketdata import macro_calendar
from pulse.marketdata.capital_com import CapitalComClient
from pulse.timeutil import utcnow
from pulse.worker.heartbeat import beat

log = logging.getLogger("pulse.worker")

NEWS_SERVICE = "collector.news"
POLYMARKET_SERVICE = "collector.polymarket"
LIVE_XAUUSD_SERVICE = "live.xauusd"
LIVE_NSXUSD_SERVICE = "live.nsxusd"
BACKUP_SERVICE = "backup.daily"
NEWS_INTERVAL_SECONDS = 30 * 60
POLYMARKET_INTERVAL_SECONDS = 60 * 60
SILENCE_CHECK_INTERVAL_SECONDS = 60 * 60
LIVE_CYCLE_INTERVAL_SECONDS = 20  # no WebSocket in V1: poll every 10-30s
MACRO_CALENDAR_INTERVAL_SECONDS = 24 * 60 * 60
MACRO_CALENDAR_FORWARD_DAYS = 90
MACRO_CALENDAR_BACKWARD_DAYS = 7
BACKUP_HOUR_UTC = 3  # low-traffic hour; fixed clock time, not "24h since last restart"

_LIVE_SERVICE_BY_INSTRUMENT = {"XAUUSD": LIVE_XAUUSD_SERVICE, "NSXUSD": LIVE_NSXUSD_SERVICE}

_capital_client: CapitalComClient | None = None
_capital_client_init_attempted = False


def _get_capital_client() -> CapitalComClient | None:
    """One long-lived client for the whole worker process -- its own
    session is opened once and auto-renewed across cycles
    (`CapitalComClient._auth_headers`), never reopened every poll.
    Returns None (not an exception) when Capital.com isn't configured,
    so every instrument just falls back to Yahoo, same as today.
    """
    global _capital_client, _capital_client_init_attempted
    if _capital_client_init_attempted:
        return _capital_client
    _capital_client_init_attempted = True

    settings = get_settings()
    if not (settings.capital_api_key and settings.capital_identifier and settings.capital_password):
        log.warning(
            "Capital.com not configured (PULSE_CAPITAL_API_KEY/IDENTIFIER/PASSWORD unset) "
            "-- live feed stays on Yahoo (PAPER retardé)"
        )
        return None
    _capital_client = CapitalComClient(
        api_key=settings.capital_api_key, identifier=settings.capital_identifier,
        password=settings.capital_password, base_url=settings.capital_base_url,
    )
    return _capital_client


def heartbeat_job() -> None:
    with get_sessionmaker()() as session:
        beat(session)
    log.info("heartbeat")


def news_collection_job() -> None:
    with get_sessionmaker()() as session, httpx.Client(timeout=30.0) as client:
        new_count = news.collect_all(client, session)
        beat(session, service=NEWS_SERVICE)
    log.info("news collection: %d new item(s)", new_count)


def polymarket_collection_job() -> None:
    with get_sessionmaker()() as session, httpx.Client(timeout=30.0) as client:
        new_count = polymarket.collect_all(client, session)
        beat(session, service=POLYMARKET_SERVICE)
    log.info("polymarket collection: %d new snapshot(s)", new_count)


def collector_silence_check_job() -> None:
    with get_sessionmaker()() as session:
        for service in (NEWS_SERVICE, POLYMARKET_SERVICE, LIVE_XAUUSD_SERVICE, LIVE_NSXUSD_SERVICE):
            if is_source_silent(session, service):
                log.warning("collector %s has been silent for over 6h", service)


def live_cycle_job() -> None:
    """One poll cycle per live instrument. Each instrument's failure
    (a Yahoo hiccup, say) is isolated from the others -- and the whole
    job never raises, since an uncaught exception here would otherwise
    let APScheduler's own error handling decide whether to keep firing
    this job at all, rather than PULSE's own collector-silence check
    (`collector_silence_check_job`) being what actually tells the user
    a feed has gone quiet.
    """
    capital_client = _get_capital_client()
    for config in LIVE_INSTRUMENTS:
        service = _LIVE_SERVICE_BY_INSTRUMENT[config.instrument]
        try:
            with get_sessionmaker()() as session:
                result = run_live_cycle(
                    session, config, risk_limits=RISK_LIMITS, capital_client=capital_client
                )
                beat(session, service=service)
            if result.feed_state == "wait":
                log.info("%s: feed stale -- WAIT, no new candidates this cycle", config.instrument)
            for event in result.events:
                detail = (
                    event.signal_state
                    if event.signal_state != "REJECT"
                    else f"REJECT: {event.rejection_reason}"
                )
                log.info(
                    "%s: new %s signal %s @ %.5f (%s)",
                    event.instrument, event.strategy, event.direction, event.entry_price, detail,
                )
        except Exception:
            log.exception("live cycle failed for %s", config.instrument)


def macro_calendar_job() -> None:
    """Keeps `macro_events` current going forward (the live engine's
    macro blackout and the macro-mean-reversion hypothesis both read
    from it): FOMC decision dates need no key; NFP/CPI/PCE/GDP need
    PULSE_FRED_API_KEY (free, see .env.example), skipped
    gracefully if it's ever unset rather than failing the whole job.
    """
    settings = get_settings()
    today = utcnow().date()
    start = today - timedelta(days=MACRO_CALENDAR_BACKWARD_DAYS)
    end = today + timedelta(days=MACRO_CALENDAR_FORWARD_DAYS)
    with get_sessionmaker()() as session:
        fomc_count = macro_calendar.import_fomc_events(session)
        fred_count = 0
        if settings.fred_api_key:
            for event_type in sorted(macro_calendar.FRED_RELEASE_IDS):
                fred_count += macro_calendar.import_fred_events(
                    session, event_type, start=start, end=end, api_key=settings.fred_api_key,
                )
        else:
            log.warning("PULSE_FRED_API_KEY not set -- skipping NFP/CPI/PCE/GDP calendar refresh")
    log.info("macro calendar: %d FOMC, %d FRED event(s)", fomc_count, fred_count)


def backup_job() -> None:
    """Daily encrypted DB backup, written locally under `backup_dir`
    (bind-mounted from the host). Skipped, not failed, if not configured
    yet -- PULSE_BACKUP_DIR/PULSE_BACKUP_PASSPHRASE are unset until both
    are filled in `.env`.
    """
    settings = get_settings()
    if not (settings.backup_dir and settings.backup_passphrase):
        log.warning("backup not configured (PULSE_BACKUP_DIR/PASSPHRASE unset) -- skipping")
        return
    try:
        path = db_backup.create_daily_backup(
            database_url=settings.database_url,
            backup_dir=Path(settings.backup_dir), passphrase=settings.backup_passphrase,
        )
        with get_sessionmaker()() as session:
            beat(session, service=BACKUP_SERVICE)
        log.info("backup job: wrote %s", path)
    except Exception:
        log.exception("backup job failed")


def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(name)s %(message)s")
    # httpx logs every request's full URL at INFO -- harmless for
    # Capital.com (credentials go in headers/body, never the URL) but
    # FRED's own API only supports putting its key in a query param
    # (macro_calendar.fetch_fred_release_dates), so this would
    # otherwise print it in plain text on every macro calendar refresh.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    scheduler = BlockingScheduler(timezone="UTC")
    scheduler.add_job(
        heartbeat_job,
        "interval",
        seconds=settings.worker_heartbeat_seconds,
        id="heartbeat",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        news_collection_job,
        "interval",
        seconds=NEWS_INTERVAL_SECONDS,
        id="news_collection",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        polymarket_collection_job,
        "interval",
        seconds=POLYMARKET_INTERVAL_SECONDS,
        id="polymarket_collection",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        collector_silence_check_job,
        "interval",
        seconds=SILENCE_CHECK_INTERVAL_SECONDS,
        id="collector_silence_check",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        live_cycle_job,
        "interval",
        seconds=LIVE_CYCLE_INTERVAL_SECONDS,
        id="live_cycle",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        macro_calendar_job,
        "interval",
        seconds=MACRO_CALENDAR_INTERVAL_SECONDS,
        id="macro_calendar",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        backup_job,
        "cron",
        hour=BACKUP_HOUR_UTC,
        minute=0,
        id="daily_backup",
        max_instances=1,
        coalesce=True,
    )
    heartbeat_job()  # report alive immediately at startup
    macro_calendar_job()  # and make sure today's macro calendar is fresh
    log.info("worker started")
    scheduler.start()


if __name__ == "__main__":
    main()
