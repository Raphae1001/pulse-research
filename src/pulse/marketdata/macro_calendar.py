"""Historical US macro-event calendar: FOMC decisions (scraped from the
Fed's own meeting-calendar page) and NFP/CPI/PCE/GDP release dates
(FRED/ALFRED's release-dates API). Feeds the Risk Engine's macro
blackout window (`pulse.risk.rules.is_within_macro_blackout`), which
could not be enforced on historical dates until this existed.

Release *times* are not given by FRED's release-dates endpoint (dates
only), so each uses its publishing agency's real, documented, standard
release time -- not a guess:
- BLS (NFP, CPI) and BEA (PCE, GDP): 8:30 AM Eastern, every release,
  barring an announced exception (e.g. a government-shutdown
  rescheduling) -- which shows up here as a different *date*, not a
  different time.
- FOMC: 2:00 PM Eastern, the Fed's own stated schedule.
"Eastern" is real US Eastern local time (EST/EDT) via `zoneinfo`, not a
fixed UTC offset -- see `csv_importer.py` for why that distinction
matters; the same DST bug found there must not be repeated here.

FOMC decision dates come straight from the Fed's own statement-page
URLs (`monetaryYYYYMMDDa.htm`), not from parsing the "27-28"-style day
ranges on the page -- a meeting that spans a month boundary (e.g.
"Oct/Nov 31-1") makes that text ambiguous to parse generically, while
the URL date is the exact, unambiguous decision day the Fed itself
publishes. A not-yet-occurred meeting has no statement link yet, so it
is naturally excluded, never guessed at.
"""

import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from pulse.db.models import MacroEvent
from pulse.timeutil import utcnow

SOURCE_FOMC = "federalreserve_gov"
SOURCE_FRED = "fred_alfred"
SOURCE_VERSION = "macro_calendar_v1"

EASTERN = ZoneInfo("America/New_York")
BLS_BEA_RELEASE_TIME_LOCAL = time(8, 30)
FOMC_DECISION_TIME_LOCAL = time(14, 0)

FOMC_CALENDAR_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
_STATEMENT_HREF_RE = re.compile(r"/newsevents/pressreleases/monetary(\d{8})a\.htm")

# FRED release IDs, confirmed 2026-11-09 by following each series's own
# "More series from <release>" link on fred.stlouisfed.org (PAYEMS ->
# Employment Situation, CPIAUCSL -> Consumer Price Index, PCEPI ->
# Personal Income and Outlays, GDP -> Gross Domestic Product).
FRED_RELEASE_IDS = {
    "NFP": 50,
    "CPI": 10,
    "PCE": 54,
    "GDP": 53,
}
FRED_API_URL = "https://api.stlouisfed.org/fred/release/dates"

USER_AGENT = "pulse-macro-calendar/0.1 (personal research tool; no credentials sent)"


def _local_to_utc(d: date, local_time: time) -> datetime:
    return datetime.combine(d, local_time, tzinfo=EASTERN).astimezone(UTC)


def _upsert_events(
    session: Session, event_type: str, source: str, dates_utc: list[datetime]
) -> int:
    if not dates_utc:
        return 0
    now = utcnow()
    rows = [
        {
            "event_type": event_type,
            "occurred_at": ts,
            "source": source,
            "source_version": SOURCE_VERSION,
            "ingested_at": now,
        }
        for ts in dates_utc
    ]
    stmt = insert(MacroEvent).values(rows)
    stmt = stmt.on_conflict_do_nothing(
        index_elements=[MacroEvent.event_type, MacroEvent.occurred_at]
    )
    session.execute(stmt)
    session.commit()
    return len(rows)


def fetch_fomc_decision_dates(client: httpx.Client | None = None) -> list[date]:
    """Scrapes the Fed's own meeting-calendar page (2021-2027, one
    page covers our whole range) for the exact decision date of every
    FOMC meeting that has already published its statement.
    """
    owns_client = client is None
    client = client or httpx.Client(timeout=30.0, headers={"User-Agent": USER_AGENT})
    try:
        response = client.get(FOMC_CALENDAR_URL)
        response.raise_for_status()
        html = response.text
    finally:
        if owns_client:
            client.close()

    return sorted(
        {date(int(m[:4]), int(m[4:6]), int(m[6:8])) for m in _STATEMENT_HREF_RE.findall(html)}
    )


def import_fomc_events(session: Session, *, client: httpx.Client | None = None) -> int:
    decision_dates = fetch_fomc_decision_dates(client)
    dates_utc = [_local_to_utc(d, FOMC_DECISION_TIME_LOCAL) for d in decision_dates]
    return _upsert_events(session, "FOMC", SOURCE_FOMC, dates_utc)


def fetch_fred_release_dates(
    release_id: int, *, start: date, end: date, api_key: str, client: httpx.Client | None = None
) -> list[date]:
    owns_client = client is None
    client = client or httpx.Client(timeout=30.0, headers={"User-Agent": USER_AGENT})
    try:
        response = client.get(
            FRED_API_URL,
            params={
                "release_id": release_id,
                "realtime_start": start.isoformat(),
                "realtime_end": end.isoformat(),
                "api_key": api_key,
                "file_type": "json",
                "sort_order": "asc",
            },
        )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            # The default message embeds the full request URL, api_key
            # included -- never let that reach a log or a re-raised
            # traceback.
            raise httpx.HTTPStatusError(
                f"FRED release/dates request failed: {exc.response.status_code} "
                f"{exc.response.reason_phrase} (release_id={release_id})",
                request=exc.request,
                response=exc.response,
            ) from None
        payload = response.json()
    finally:
        if owns_client:
            client.close()
    return [date.fromisoformat(row["date"]) for row in payload.get("release_dates", [])]


def import_fred_events(
    session: Session,
    event_type: str,
    *,
    start: date,
    end: date,
    api_key: str,
    client: httpx.Client | None = None,
) -> int:
    if event_type not in FRED_RELEASE_IDS:
        raise ValueError(
            f"unknown FRED event_type {event_type!r}; choose from {sorted(FRED_RELEASE_IDS)}"
        )
    release_dates = fetch_fred_release_dates(
        FRED_RELEASE_IDS[event_type], start=start, end=end, api_key=api_key, client=client
    )
    dates_utc = [_local_to_utc(d, BLS_BEA_RELEASE_TIME_LOCAL) for d in release_dates]
    return _upsert_events(session, event_type, SOURCE_FRED, dates_utc)


def load_macro_events(session: Session, start: date, end: date) -> list[datetime]:
    """What `pulse.risk.rules.is_within_macro_blackout` (and the
    backtest's `macro_events` parameter) actually consumes: a flat
    list of UTC timestamps, regardless of event type.
    """
    start_ts = datetime.combine(start, datetime.min.time(), tzinfo=UTC)
    end_ts = datetime.combine(end, datetime.min.time(), tzinfo=UTC) + timedelta(days=1)
    rows = session.scalars(
        select(MacroEvent.occurred_at).where(
            MacroEvent.occurred_at >= start_ts, MacroEvent.occurred_at < end_ts
        )
    ).all()
    return list(rows)
