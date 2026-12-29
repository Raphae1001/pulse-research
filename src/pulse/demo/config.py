"""Fixed parameters of the demo replay. Nothing here touches the live
configuration (`pulse.live.config`): the demo has its own fictitious
broker, its own limits and its own replay window.
"""

from datetime import UTC, datetime, time
from decimal import Decimal
from pathlib import Path

from pulse.broker_config import load_broker_config
from pulse.live.engine import LiveInstrumentConfig
from pulse.risk.limits import RiskLimits
from pulse.strategy.costs import CostModel

INSTRUMENT = "XAUUSD"
DATA_FILE = "HISTDATA_COM_ASCII_XAUUSD_M12025.zip"
# Bars before REPLAY_START only warm up the indicators.
DATA_START = datetime(2025, 4, 1, tzinfo=UTC)
# The demo clock is frozen here. The day was picked by hand because it
# exercises the daily-loss pause (two stop-losses, then rejections), not as
# a sample of performance.
AS_OF = datetime(2025, 5, 7, 20, 0, tzinfo=UTC)
# Paper trading starts flat at midnight of that day: a position carried over
# from the day before would weigh on it without being counted on screen.
REPLAY_START = AS_OF.replace(hour=0)

BROKER_CONFIG_PATH = Path(__file__).resolve().parents[3] / "config" / "broker_demo.yaml"
BROKER_CONFIG = load_broker_config(BROKER_CONFIG_PATH)
CURRENCY = BROKER_CONFIG.account.currency
COST_MODEL = CostModel.from_broker_config(BROKER_CONFIG)
# The engine's field is named `..._ils`; it holds an amount in the account
# currency, here demo USD (usd_to_ils = 1).
RISK_LIMITS = RiskLimits(
    daily_loss_pause_ils=Decimal("40"),
    # In UTC (tz_name below). Like the live default, half an hour before the
    # broker's daily close, here 17:00 New York, 21:00 UTC on the replayed day.
    no_overnight_cutoff_local_time=time(20, 30),
)

INSTRUMENT_CONFIG = LiveInstrumentConfig(
    instrument=INSTRUMENT,
    yahoo_symbol="",  # the demo never calls a market feed
    broker_config=BROKER_CONFIG,
    cost_model=COST_MODEL,
    capital_independent=False,
    tz_name="UTC",
)
