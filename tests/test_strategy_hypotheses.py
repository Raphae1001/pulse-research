from datetime import UTC, datetime, timedelta

import pandas as pd

from pulse.strategy.hypotheses import (
    generate_asian_range_mean_reversion_signals,
    generate_london_open_momentum_signals,
    generate_macro_drift_signals,
    generate_macro_mean_reversion_signals,
    generate_new_york_open_momentum_signals,
    generate_weekend_gap_fade_signals,
)


def _ohlc(prices: dict[datetime, float], *, spread: float = 1.0) -> pd.DataFrame:
    idx = pd.DatetimeIndex(sorted(prices))
    closes = [prices[ts] for ts in idx]
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c + spread for c in closes],
            "low": [c - spread for c in closes],
            "close": closes,
        },
        index=idx,
    )


def _m5_range(start: datetime, n: int) -> list[datetime]:
    return [start + timedelta(minutes=5 * i) for i in range(n)]


def test_london_open_momentum_enters_in_the_direction_of_the_window_move():
    # 2024-01-02 is winter in the UK (GMT, no DST) -- 08:00-08:30 local = UTC.
    day_start = datetime(2024, 1, 2, 0, 0, tzinfo=UTC)
    times = _m5_range(day_start, 288)  # full day of M5 bars
    prices = dict.fromkeys(times, 2000.0)
    # Push the price up steadily through the 08:00-08:30 window.
    for t in times:
        if datetime(2024, 1, 2, 8, 0, tzinfo=UTC) <= t <= datetime(2024, 1, 2, 8, 30, tzinfo=UTC):
            prices[t] = 2000.0 + (t - datetime(2024, 1, 2, 8, 0, tzinfo=UTC)).total_seconds() / 60
    # Give ATR(14) some real variation to warm up on (flat series -> ATR=0 -> skipped).
    for i, t in enumerate(times[:50]):
        prices[t] = 2000.0 + (i % 5) * 0.3

    trigger = _ohlc(prices)
    signals = generate_london_open_momentum_signals(trigger)

    assert len(signals) == 1
    assert signals[0].direction == "long"
    assert signals[0].ts == datetime(2024, 1, 2, 8, 30, tzinfo=UTC)


def test_london_and_new_york_windows_differ_in_utc_across_dst():
    # Pick a summer date: London (BST, UTC+1) and New York (EDT, UTC-4)
    # windows must land at different UTC hours than the winter case.
    day_start = datetime(2024, 7, 1, 0, 0, tzinfo=UTC)
    times = _m5_range(day_start, 288)
    prices = dict.fromkeys(times, 2000.0)
    for i, t in enumerate(times[:50]):
        prices[t] = 2000.0 + (i % 5) * 0.3  # ATR warmup noise
    # London summer window (08:00-08:30 BST = 07:00-07:30 UTC) -- ramp
    # up through the window so window_open != window_close.
    window_start = datetime(2024, 7, 1, 7, 0, tzinfo=UTC)
    window_end = datetime(2024, 7, 1, 7, 30, tzinfo=UTC)
    for t in times:
        if window_start <= t <= window_end:
            prices[t] = 2000.0 + (t - window_start).total_seconds() / 60

    trigger = _ohlc(prices)
    london_signals = generate_london_open_momentum_signals(trigger)
    assert len(london_signals) == 1
    assert london_signals[0].ts == datetime(2024, 7, 1, 7, 30, tzinfo=UTC)


def test_new_york_open_momentum_uses_the_nyse_open_convention():
    day_start = datetime(2024, 1, 2, 0, 0, tzinfo=UTC)
    times = _m5_range(day_start, 288)
    prices = dict.fromkeys(times, 2000.0)
    for i, t in enumerate(times[:50]):
        prices[t] = 2000.0 + (i % 5) * 0.3
    # NY winter window: 09:30-10:00 EST = 14:30-15:00 UTC -- ramp down
    # through the window so window_open != window_close.
    window_start = datetime(2024, 1, 2, 14, 30, tzinfo=UTC)
    window_end = datetime(2024, 1, 2, 15, 0, tzinfo=UTC)
    for t in times:
        if window_start <= t <= window_end:
            prices[t] = 2000.0 - (t - window_start).total_seconds() / 60  # moves down

    trigger = _ohlc(prices)
    signals = generate_new_york_open_momentum_signals(trigger)
    assert len(signals) == 1
    assert signals[0].direction == "short"
    assert signals[0].ts == window_end


def test_macro_drift_enters_in_the_direction_of_the_post_event_move():
    start = datetime(2024, 1, 2, 12, 0, tzinfo=UTC)
    times = _m5_range(start, 50)
    prices = dict.fromkeys(times, 2000.0)
    for i, t in enumerate(times):
        prices[t] = 2000.0 + (i % 5) * 0.3  # ATR warmup noise
    event_ts = datetime(2024, 1, 2, 12, 30, tzinfo=UTC)
    entry_ts = event_ts + timedelta(minutes=20)  # the real default drift
    prices[entry_ts] = prices[event_ts] + 10.0  # big up-move since the event

    trigger = _ohlc(prices)
    signals = generate_macro_drift_signals(trigger, macro_events=[event_ts], atr_period=3)

    assert len(signals) == 1
    assert signals[0].direction == "long"
    assert signals[0].ts == entry_ts


def test_macro_mean_reversion_enters_against_the_post_event_move():
    start = datetime(2024, 1, 2, 12, 0, tzinfo=UTC)
    times = _m5_range(start, 50)
    prices = dict.fromkeys(times, 2000.0)
    for i, t in enumerate(times):
        prices[t] = 2000.0 + (i % 5) * 0.3  # ATR warmup noise
    event_ts = datetime(2024, 1, 2, 12, 30, tzinfo=UTC)
    entry_ts = event_ts + timedelta(minutes=20)  # same delay as hyp_macro_drift
    prices[entry_ts] = prices[event_ts] + 10.0  # big up-move since the event

    trigger = _ohlc(prices)
    signals = generate_macro_mean_reversion_signals(trigger, macro_events=[event_ts], atr_period=3)

    assert len(signals) == 1
    assert signals[0].direction == "short"  # fades the up-move -- opposite of hyp_macro_drift
    assert signals[0].ts == entry_ts


def test_macro_mean_reversion_is_the_exact_mirror_of_macro_drift():
    start = datetime(2024, 1, 2, 12, 0, tzinfo=UTC)
    times = _m5_range(start, 50)
    prices = dict.fromkeys(times, 2000.0)
    for i, t in enumerate(times):
        prices[t] = 2000.0 + (i % 7) * 0.4
    event_ts = datetime(2024, 1, 2, 12, 30, tzinfo=UTC)
    entry_ts = event_ts + timedelta(minutes=20)
    prices[entry_ts] = prices[event_ts] - 5.0  # down-move this time

    trigger = _ohlc(prices)
    drift = generate_macro_drift_signals(trigger, macro_events=[event_ts], atr_period=3)
    reversion = generate_macro_mean_reversion_signals(
        trigger, macro_events=[event_ts], atr_period=3
    )

    assert len(drift) == len(reversion) == 1
    assert drift[0].ts == reversion[0].ts
    assert drift[0].entry_price == reversion[0].entry_price
    assert drift[0].stop_distance == reversion[0].stop_distance
    assert drift[0].direction != reversion[0].direction


def test_macro_drift_skips_a_move_too_small_to_be_signal():
    start = datetime(2024, 1, 2, 12, 0, tzinfo=UTC)
    times = _m5_range(start, 50)
    prices = dict.fromkeys(times, 2000.0)
    for i, t in enumerate(times):
        prices[t] = 2000.0 + (i % 5) * 0.3
    event_ts = datetime(2024, 1, 2, 12, 30, tzinfo=UTC)
    entry_ts = event_ts + timedelta(minutes=20)
    prices[entry_ts] = prices[event_ts] + 0.001  # negligible move

    trigger = _ohlc(prices)
    signals = generate_macro_drift_signals(trigger, macro_events=[event_ts])
    assert signals == []


def test_macro_drift_skips_an_event_outside_the_data_range():
    trigger = _ohlc({t: 2000.0 + (i % 5) * 0.3 for i, t in enumerate(_m5_range(
        datetime(2024, 1, 2, tzinfo=UTC), 20
    ))})
    far_future_event = datetime(2030, 1, 1, tzinfo=UTC)
    assert generate_macro_drift_signals(trigger, macro_events=[far_future_event]) == []


def test_asian_range_mean_reversion_fades_a_large_deviation_in_session():
    start = datetime(2024, 1, 2, 0, 0, tzinfo=UTC)
    times = _m5_range(start, 288)
    prices = dict.fromkeys(times, 2000.0)
    for i, t in enumerate(times[:30]):
        prices[t] = 2000.0 + (i % 5) * 0.3  # warm up SMA(20) and ATR with real variation
    spike_ts = datetime(2024, 1, 2, 3, 0, tzinfo=UTC)  # inside 00:00-07:00 UTC
    prices[spike_ts] = 2100.0  # far above its own rolling mean

    trigger = _ohlc(prices)
    signals = generate_asian_range_mean_reversion_signals(trigger)

    matching = [s for s in signals if s.ts == spike_ts]
    assert len(matching) == 1
    assert matching[0].direction == "short"  # price far above mean -> fade down


def test_asian_range_mean_reversion_ignores_hours_outside_the_session():
    start = datetime(2024, 1, 2, 0, 0, tzinfo=UTC)
    times = _m5_range(start, 288)
    prices = dict.fromkeys(times, 2000.0)
    for i, t in enumerate(times[:30]):
        prices[t] = 2000.0 + (i % 5) * 0.3
    spike_ts = datetime(2024, 1, 2, 12, 0, tzinfo=UTC)  # outside 00:00-07:00 UTC
    prices[spike_ts] = 2100.0

    trigger = _ohlc(prices)
    signals = generate_asian_range_mean_reversion_signals(trigger)
    assert all(s.ts != spike_ts for s in signals)


def test_weekend_gap_fade_enters_against_a_large_reopen_gap():
    before_gap = [
        datetime(2024, 1, 5, 21, 50, tzinfo=UTC) + timedelta(minutes=5 * i) for i in range(5)
    ]
    reopen = datetime(2024, 1, 7, 22, 0, tzinfo=UTC)  # > 6h after the last pre-gap bar
    after_gap = [reopen + timedelta(minutes=5 * i) for i in range(10)]

    prices = {}
    for i, t in enumerate(before_gap):
        prices[t] = 2000.0 + (i % 3) * 0.3  # ATR warmup noise
    prices[reopen] = 2010.0  # gapped up on reopen
    for t in after_gap[1:]:
        prices[t] = 2010.0

    trigger = _ohlc(prices)
    signals = generate_weekend_gap_fade_signals(trigger, atr_period=3)

    assert len(signals) == 1
    assert signals[0].ts == reopen
    assert signals[0].direction == "short"  # fade the up-gap


def test_weekend_gap_fade_ignores_an_ordinary_small_m5_to_m5_gap():
    times = _m5_range(datetime(2024, 1, 2, tzinfo=UTC), 30)
    prices = {t: 2000.0 + (i % 3) * 0.3 for i, t in enumerate(times)}
    trigger = _ohlc(prices)
    assert generate_weekend_gap_fade_signals(trigger) == []
