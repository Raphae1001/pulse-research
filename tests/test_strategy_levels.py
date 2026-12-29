import pandas as pd
import pytest

from pulse.strategy.levels import (
    PIVOT_LOOKAHEAD,
    generate_level_breakout_rebound_signals,
    swing_levels,
)

N_BARS = 80
PIVOT_INDEX = 15
PIVOT_HIGH = 105.0


def _frame(n: int = N_BARS) -> pd.DataFrame:
    idx = pd.date_range("2026-01-01", periods=n, freq="5min", tz="UTC")
    # Strictly increasing, unique baseline (no ties -> no spurious
    # pivots), with one unambiguous spike at PIVOT_INDEX.
    high = [50.0 + 0.001 * i for i in range(n)]
    high[PIVOT_INDEX] = PIVOT_HIGH
    high_s = pd.Series(high, index=idx)
    low_s = high_s - 1.0
    close_s = high_s - 0.5
    open_s = close_s
    return pd.DataFrame({"open": open_s, "high": high_s, "low": low_s, "close": close_s})


class TestSwingLevels:
    def test_a_resistance_level_is_not_knowable_before_it_is_confirmed(self):
        trigger = _frame()
        resistance, _ = swing_levels(trigger["high"], trigger["low"])
        confirmed_at = PIVOT_INDEX + PIVOT_LOOKAHEAD
        assert resistance.iloc[:confirmed_at].isna().all()

    def test_the_resistance_level_appears_exactly_when_confirmed(self):
        trigger = _frame()
        resistance, _ = swing_levels(trigger["high"], trigger["low"])
        confirmed_at = PIVOT_INDEX + PIVOT_LOOKAHEAD
        assert resistance.iloc[confirmed_at] == pytest.approx(PIVOT_HIGH)

    def test_support_is_the_mirror_of_resistance_for_a_trough(self):
        n = N_BARS
        idx = pd.date_range("2026-01-01", periods=n, freq="5min", tz="UTC")
        low = [50.0 - 0.001 * i for i in range(n)]
        low[PIVOT_INDEX] = 10.0  # a clear trough, well below the (slowly falling) baseline
        low_s = pd.Series(low, index=idx)
        high_s = low_s + 1.0
        trigger = pd.DataFrame(
            {"open": high_s, "high": high_s, "low": low_s, "close": high_s - 0.5}
        )
        _, support = swing_levels(trigger["high"], trigger["low"])
        confirmed_at = PIVOT_INDEX + PIVOT_LOOKAHEAD
        assert support.iloc[confirmed_at] == pytest.approx(10.0)
        assert support.iloc[:confirmed_at].isna().all()


class TestLevelBreakoutReboundSignals:
    def test_a_strong_close_above_a_confirmed_resistance_is_a_long_breakout(self):
        trigger = _frame()
        confirmed_at = PIVOT_INDEX + PIVOT_LOOKAHEAD
        breakout_index = confirmed_at + 10
        trigger.loc[trigger.index[breakout_index], ["open", "high", "low", "close"]] = [
            299.0, 301.0, 298.0, 300.0,
        ]

        candidates = generate_level_breakout_rebound_signals(trigger)
        breakout = [c for c in candidates if c.strategy == "hyp_level_breakout"]
        assert any(
            c.ts == trigger.index[breakout_index] and c.direction == "long" for c in breakout
        )

    def test_no_breakout_signal_before_the_level_is_confirmed(self):
        trigger = _frame()
        # A huge close right at the pivot bar itself -- the level isn't
        # confirmed yet (PIVOT_LOOKAHEAD bars haven't passed), so this
        # must not count as a breakout of a level that doesn't exist yet.
        trigger.loc[trigger.index[PIVOT_INDEX], "close"] = 300.0
        candidates = generate_level_breakout_rebound_signals(trigger)
        assert not any(c.strategy == "hyp_level_breakout" for c in candidates)

    def test_a_rejected_poke_above_resistance_is_a_short_rebound(self):
        trigger = _frame()
        confirmed_at = PIVOT_INDEX + PIVOT_LOOKAHEAD
        rebound_index = confirmed_at + 10
        # Pokes up to the level (within LEVEL_PROXIMITY_ATR) but closes
        # back below it -- a rejection, not a breakout.
        trigger.loc[trigger.index[rebound_index], ["open", "high", "low", "close"]] = [
            52.0, PIVOT_HIGH - 0.05, 51.0, 52.0,
        ]

        candidates = generate_level_breakout_rebound_signals(trigger)
        rebound = [c for c in candidates if c.strategy == "hyp_level_rebound"]
        assert any(
            c.ts == trigger.index[rebound_index] and c.direction == "short" for c in rebound
        )

    def test_a_small_poke_that_neither_breaks_nor_nears_the_level_signals_nothing(self):
        trigger = _frame()
        confirmed_at = PIVOT_INDEX + PIVOT_LOOKAHEAD
        quiet_index = confirmed_at + 10
        ts = trigger.index[quiet_index]
        trigger.loc[ts, ["open", "high", "low", "close"]] = [52.0, 53.0, 51.0, 52.0]

        candidates = generate_level_breakout_rebound_signals(trigger)
        assert not any(c.ts == ts for c in candidates)

    def test_every_candidate_has_a_positive_stop_distance(self):
        trigger = _frame()
        trigger.loc[trigger.index[60], ["open", "high", "low", "close"]] = [
            299.0, 301.0, 298.0, 300.0,
        ]
        candidates = generate_level_breakout_rebound_signals(trigger)
        assert all(c.stop_distance > 0 for c in candidates)
