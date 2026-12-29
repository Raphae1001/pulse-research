from datetime import timedelta
from decimal import Decimal

from pulse.db.models import SignalState, TradeRecord
from pulse.live.alert_format import compute_alert_fields
from pulse.timeutil import utcnow


def _trade(
    *, instrument="XAUUSD", direction="long", entry_price=Decimal("2000"),
    stop_distance=Decimal("1.0"), take_profit_r=Decimal("2.0"),
) -> TradeRecord:
    now = utcnow()
    return TradeRecord(
        mode="paper", instrument=instrument, strategy="trend_pullback", direction=direction,
        ts=now, entry_price=entry_price, stop_distance=stop_distance,
        take_profit_r=take_profit_r, min_hold_until_ts=now + timedelta(minutes=15),
        max_hold_until_ts=now + timedelta(hours=4), signal_state=SignalState.BUY,
        rejection_reason=None, reason="test", status="open", created_at=now,
    )


class TestComputeAlertFields:
    def test_long_stop_and_take_profit_prices(self):
        fields = compute_alert_fields(
            _trade(direction="long", entry_price=Decimal("2000"), stop_distance=Decimal("1.5"),
                   take_profit_r=Decimal("2.0"))
        )
        assert fields.direction_label == "ACHETE"
        assert fields.stop_price == Decimal("1998.50000")
        assert fields.take_profit_price == Decimal("2003.00000")

    def test_short_stop_and_take_profit_prices(self):
        fields = compute_alert_fields(
            _trade(direction="short", entry_price=Decimal("2000"), stop_distance=Decimal("1.5"),
                   take_profit_r=Decimal("2.0"))
        )
        assert fields.direction_label == "VENDS"
        assert fields.stop_price == Decimal("2001.50000")
        assert fields.take_profit_price == Decimal("1997.00000")

    def test_fills_in_real_risk_and_gain_for_an_instrument_with_real_sizing(self):
        fields = compute_alert_fields(_trade(instrument="XAUUSD"))
        assert fields.size_oz is not None
        assert fields.stake_ils is not None
        assert fields.stop_loss_ils is not None
        assert fields.stop_loss_ils > 0
        assert fields.take_profit_gain_ils is not None
        assert fields.take_profit_gain_ils > fields.stop_loss_ils  # TP ratio > 1

    def test_leaves_risk_and_gain_null_for_a_capital_independent_instrument(self):
        fields = compute_alert_fields(_trade(instrument="NSXUSD"))
        assert fields.size_oz is None
        assert fields.stake_ils is None
        assert fields.stop_loss_ils is None
        assert fields.take_profit_gain_ils is None
        # Stop/TP prices are still computed -- those don't need real sizing.
        assert fields.stop_price is not None
        assert fields.take_profit_price is not None

    def test_leaves_risk_and_gain_null_for_an_unknown_instrument(self):
        fields = compute_alert_fields(_trade(instrument="UNKNOWNUSD"))
        assert fields.stop_loss_ils is None
        assert fields.take_profit_gain_ils is None
