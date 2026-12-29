from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from pulse.broker_config import load_broker_config
from pulse.risk.rules import is_within_macro_blackout, is_within_trading_pause, next_forced_exit

TRADING_HOURS = load_broker_config().trading_hours


def test_is_within_trading_pause_detects_the_daily_maintenance_window():
    # 00:30 Asia/Jerusalem (UTC+2 in November) is 22:30 UTC the day before.
    inside = datetime(2024, 1, 1, 22, 30, tzinfo=UTC)
    outside = datetime(2024, 1, 1, 20, 0, tzinfo=UTC)  # 22:00 local, well before the pause

    assert is_within_trading_pause(inside, TRADING_HOURS)
    assert not is_within_trading_pause(outside, TRADING_HOURS)


def test_next_forced_exit_same_day_when_before_the_cutoff():
    ts = datetime(2024, 1, 1, 10, 0, tzinfo=UTC)  # 12:00 local, well before 23:30
    deadline = next_forced_exit(ts, cutoff_local_time=time(23, 30), tz_name="Asia/Jerusalem")

    assert deadline.date() == ts.date()
    assert deadline.astimezone(ZoneInfo("Asia/Jerusalem")).time() == time(23, 30)


def test_next_forced_exit_rolls_to_the_next_day_when_already_past_the_cutoff():
    ts = datetime(2024, 1, 1, 21, 45, tzinfo=UTC)  # 23:45 local, already past 23:30
    deadline = next_forced_exit(ts, cutoff_local_time=time(23, 30), tz_name="Asia/Jerusalem")

    assert deadline > ts
    assert deadline.astimezone(ZoneInfo("Asia/Jerusalem")).date() == date(2024, 1, 2)


def test_is_within_macro_blackout_checks_a_symmetric_window():
    event = datetime(2024, 1, 1, 14, 30, tzinfo=UTC)
    events = [event]

    just_inside = datetime(2024, 1, 1, 14, 44, tzinfo=UTC)
    just_outside = datetime(2024, 1, 1, 14, 46, tzinfo=UTC)

    assert is_within_macro_blackout(just_inside, events, blackout_minutes=15)
    assert not is_within_macro_blackout(just_outside, events, blackout_minutes=15)


def test_is_within_macro_blackout_is_a_noop_with_no_events():
    assert not is_within_macro_blackout(datetime(2024, 1, 1, tzinfo=UTC), [], blackout_minutes=15)
