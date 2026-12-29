from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from pulse.strategy.labeling import label_trailing_stop, label_triple_barrier


def _series(values: list[float], start: datetime = datetime(2024, 1, 2, tzinfo=UTC)) -> pd.Series:
    idx = pd.DatetimeIndex([start + timedelta(minutes=i) for i in range(len(values))])
    return pd.Series(values, index=idx)


def test_long_trade_hits_take_profit_first():
    close = _series([100.0, 101.0, 102.0, 106.0, 103.0])
    high = close + 0.5
    low = close - 0.5

    result = label_triple_barrier(
        high,
        low,
        close,
        entry_index=0,
        entry_price=100.0,
        direction="long",
        stop_distance=2.0,
        take_profit_r=2.0,
        max_bars=4,
    )

    assert result.outcome == "tp"
    assert result.r_multiple == pytest.approx(2.0)
    assert result.exit_price == pytest.approx(104.0)  # 100 + 2*2
    assert result.bars_held == 3  # TP's own high (106+0.5=106.5) clears 104 on bar index 3


def test_long_trade_hits_stop_loss_first():
    close = _series([100.0, 99.0, 97.0, 96.0, 95.0])
    high = close + 0.5
    low = close - 0.5

    result = label_triple_barrier(
        high,
        low,
        close,
        entry_index=0,
        entry_price=100.0,
        direction="long",
        stop_distance=2.0,
        take_profit_r=3.0,
        max_bars=4,
    )

    assert result.outcome == "sl"
    assert result.r_multiple == pytest.approx(-1.0)
    assert result.exit_price == pytest.approx(98.0)


def test_long_trade_times_out_with_realized_r_from_close():
    close = _series([100.0, 100.3, 100.6, 100.9])
    high = close + 0.1
    low = close - 0.1

    result = label_triple_barrier(
        high,
        low,
        close,
        entry_index=0,
        entry_price=100.0,
        direction="long",
        stop_distance=2.0,
        take_profit_r=5.0,
        max_bars=3,
    )

    assert result.outcome == "time"
    assert result.bars_held == 3
    assert result.r_multiple == pytest.approx((100.9 - 100.0) / 2.0)


def test_a_bar_touching_both_barriers_resolves_to_stop_loss():
    close = _series([100.0, 100.0])
    high = pd.Series([100.5, 110.0], index=close.index)  # bar 1 clears TP (104)...
    low = pd.Series([99.5, 90.0], index=close.index)  # ...but also clears SL (98)

    result = label_triple_barrier(
        high,
        low,
        close,
        entry_index=0,
        entry_price=100.0,
        direction="long",
        stop_distance=2.0,
        take_profit_r=2.0,
        max_bars=2,
    )

    assert result.outcome == "sl"


def test_short_trade_mirrors_long():
    close = _series([100.0, 99.0, 98.0, 95.0])
    high = close + 0.5
    low = close - 0.5

    result = label_triple_barrier(
        high,
        low,
        close,
        entry_index=0,
        entry_price=100.0,
        direction="short",
        stop_distance=2.0,
        take_profit_r=2.0,
        max_bars=3,
    )

    assert result.outcome == "tp"
    assert result.exit_price == pytest.approx(96.0)  # 100 - 2*2


def test_rejects_a_non_positive_stop_distance():
    close = _series([100.0, 101.0])
    with pytest.raises(ValueError, match="positive"):
        label_triple_barrier(
            close,
            close,
            close,
            entry_index=0,
            entry_price=100.0,
            direction="long",
            stop_distance=0.0,
            take_profit_r=2.0,
            max_bars=1,
        )


def test_rejects_max_bars_below_min_hold_bars():
    close = _series([100.0, 101.0])
    with pytest.raises(ValueError, match="min_hold_bars"):
        label_triple_barrier(
            close,
            close,
            close,
            entry_index=0,
            entry_price=100.0,
            direction="long",
            stop_distance=2.0,
            take_profit_r=2.0,
            max_bars=1,
            min_hold_bars=5,
        )


@pytest.mark.parametrize("min_hold_bars", [0, 1, 5, 15])
def test_stop_loss_can_trigger_before_the_minimum_hold(min_hold_bars):
    """The stop-loss is a real order sitting at the broker from the
    moment the position opens -- it must resolve the instant price
    crosses it, minimum hold or not. Ignoring it during the minimum
    hold would understate real losses and silently blow through the 2%
    risk limit, which is exactly the bug this guards against.
    """
    n = 30
    close = _series([100.0] + [90.0] * (n - 1))  # a hard drop right after entry
    high = close + 0.5
    low = close - 0.5

    result = label_triple_barrier(
        high,
        low,
        close,
        entry_index=0,
        entry_price=100.0,
        direction="long",
        stop_distance=2.0,
        take_profit_r=2.0,
        max_bars=n - 1,
        min_hold_bars=min_hold_bars,
    )

    assert result.outcome == "sl"
    assert result.bars_held == 1  # never delayed by the minimum hold


@pytest.mark.parametrize("min_hold_bars", [1, 5, 15])
def test_take_profit_is_suppressed_before_the_minimum_hold_then_works_normally(min_hold_bars):
    """TP (a voluntary exit) doesn't exist yet before the minimum hold:
    an early touch changes nothing, and once the gate opens, TP is
    judged on that later bar's own price -- never a level touched and
    since given back during the suppressed window.
    """
    n = 30
    # Touches TP (104) at bar 1, pulls back below it, then touches TP
    # again right as the gate opens at min_hold_bars.
    prices = [100.0, 105.0] + [100.0] * (min_hold_bars - 1) + [104.5] + [100.0] * n
    close = _series(prices[:n])
    high = close + 0.5
    low = close - 0.5

    result = label_triple_barrier(
        high,
        low,
        close,
        entry_index=0,
        entry_price=100.0,
        direction="long",
        stop_distance=2.0,
        take_profit_r=2.0,
        max_bars=n - 1,
        min_hold_bars=min_hold_bars,
    )

    assert result.outcome == "tp"
    assert result.bars_held == min_hold_bars + 1  # the later touch, not the earlier one


def test_take_profit_never_fires_during_the_suppressed_window_even_if_never_touched_again():
    n = 20
    min_hold_bars = 5
    # Touches TP at bar 2, then goes flat for the rest -- TP must not
    # register retroactively once the gate opens.
    close = _series([100.0, 100.0, 105.0] + [100.0] * (n - 3))
    high = close + 0.5
    low = close - 0.5

    result = label_triple_barrier(
        high,
        low,
        close,
        entry_index=0,
        entry_price=100.0,
        direction="long",
        stop_distance=2.0,
        take_profit_r=2.0,
        max_bars=n - 1,
        min_hold_bars=min_hold_bars,
    )

    assert result.outcome == "time"
    assert result.bars_held == n - 1


@pytest.mark.parametrize("min_hold_bars", [1, 5, 15])
def test_time_barrier_is_also_suppressed_before_the_minimum_hold(min_hold_bars):
    n = 30
    close = _series([100.0] * n)  # flat: never hits TP or SL
    high = close + 0.1
    low = close - 0.1

    result = label_triple_barrier(
        high,
        low,
        close,
        entry_index=0,
        entry_price=100.0,
        direction="long",
        stop_distance=2.0,
        take_profit_r=2.0,
        max_bars=min_hold_bars,  # the earliest max_bars allowed for this min_hold
        min_hold_bars=min_hold_bars,
    )

    assert result.outcome == "time"
    assert result.bars_held == min_hold_bars


class TestLabelTrailingStop:
    def test_hits_the_original_stop_before_ever_reaching_breakeven(self):
        close = _series([100.0, 99.0, 97.0, 96.0, 95.0])
        high = close + 0.5
        low = close - 0.5

        result = label_trailing_stop(
            high, low, close, entry_index=0, entry_price=100.0, direction="long",
            stop_distance=2.0, max_bars=4,
        )

        assert result.outcome == "sl"
        assert result.r_multiple == pytest.approx(-1.0)
        assert result.exit_price == pytest.approx(98.0)

    def test_moves_stop_to_breakeven_after_1r_then_exits_there_on_retracement(self):
        # Bar 1 reaches +1R (high=103, trigger=102), then retraces to
        # breakeven (entry=100) by bar 3.
        close = _series([100.0, 102.5, 101.0, 99.5, 99.0])
        high = close + 0.5
        low = close - 0.5

        result = label_trailing_stop(
            high, low, close, entry_index=0, entry_price=100.0, direction="long",
            stop_distance=2.0, max_bars=4, breakeven_trigger_r=1.0,
        )

        assert result.outcome == "sl"  # a real stop fill, just at a better price
        assert result.r_multiple == pytest.approx(0.0)
        assert result.exit_price == pytest.approx(100.0)

    def test_runs_to_the_time_barrier_once_comfortably_past_breakeven(self):
        close = _series([100.0, 103.0, 104.0, 105.0, 106.0])
        high = close + 0.5
        low = close - 0.5

        result = label_trailing_stop(
            high, low, close, entry_index=0, entry_price=100.0, direction="long",
            stop_distance=2.0, max_bars=4, breakeven_trigger_r=1.0,
        )

        assert result.outcome == "time"
        assert result.r_multiple == pytest.approx(3.0)  # (106-100)/2
        assert result.bars_held == 4

    def test_short_direction_moves_stop_to_breakeven_symmetrically(self):
        close = _series([100.0, 97.5, 99.0, 100.5, 101.0])
        high = close + 0.5
        low = close - 0.5

        result = label_trailing_stop(
            high, low, close, entry_index=0, entry_price=100.0, direction="short",
            stop_distance=2.0, max_bars=4, breakeven_trigger_r=1.0,
        )

        assert result.outcome == "sl"
        assert result.r_multiple == pytest.approx(0.0)
        assert result.exit_price == pytest.approx(100.0)

    def test_original_stop_still_checked_inside_the_minimum_hold(self):
        close = _series([100.0, 95.0, 94.0, 93.0, 92.0])
        high = close + 0.5
        low = close - 0.5

        result = label_trailing_stop(
            high, low, close, entry_index=0, entry_price=100.0, direction="long",
            stop_distance=2.0, max_bars=4, min_hold_bars=3,
        )

        assert result.outcome == "sl"
        assert result.bars_held == 1

    def test_rejects_a_non_positive_breakeven_trigger(self):
        close = _series([100.0, 100.0])
        with pytest.raises(ValueError, match="breakeven_trigger_r"):
            label_trailing_stop(
                close, close, close, entry_index=0, entry_price=100.0, direction="long",
                stop_distance=2.0, max_bars=1, breakeven_trigger_r=0.0,
            )
