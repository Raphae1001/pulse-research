"""Stateless schedule/rule checks shared by the backtest and the live
Risk Engine. Each answers one question from just the inputs it's given;
the caller (the backtest's sequential simulation, or the live engine)
owns the actual day-by-day bookkeeping.
"""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from pulse.broker_config import TradingHours


def local_date(ts: datetime, tz_name: str) -> date:
    return ts.astimezone(ZoneInfo(tz_name)).date()


def is_within_trading_pause(ts: datetime, trading_hours: TradingHours) -> bool:
    """The broker's daily maintenance pause (e.g. 00:00-01:00 local time)."""
    local = ts.astimezone(ZoneInfo(trading_hours.timezone))
    start = trading_hours.daily_pause.start_local_time
    end = trading_hours.daily_pause.end_local_time
    return start <= local.time() < end


def next_forced_exit(ts: datetime, *, cutoff_local_time: time, tz_name: str) -> datetime:
    """The next no-overnight deadline at or after `ts`: today's cutoff
    in `tz_name` if `ts` is still before it, otherwise tomorrow's.
    """
    tz = ZoneInfo(tz_name)
    local = ts.astimezone(tz)
    cutoff_today = local.replace(
        hour=cutoff_local_time.hour, minute=cutoff_local_time.minute, second=0, microsecond=0
    )
    if local >= cutoff_today:
        cutoff_today += timedelta(days=1)
    return cutoff_today.astimezone(ts.tzinfo)


def is_within_macro_blackout(
    ts: datetime, macro_events: list[datetime], blackout_minutes: int
) -> bool:
    """No new signal within `blackout_minutes` either side of a major
    macro announcement. `macro_events` is supplied by the caller
    (`pulse.marketdata.macro_calendar`) -- an empty list makes this a
    no-op, not a claim that there is nothing to block around.
    """
    window = timedelta(minutes=blackout_minutes)
    return any(abs(ts - event) <= window for event in macro_events)
