"""Shared live-instrument configuration: XAUUSD (contract spec from the
broker config) and NSXUSD (`capital_independent=True` -- no spec for it
yet, see `pulse.live.engine`'s own docstring for why). Used by both the
worker (`run_live_cycle`) and the API (Dashboard/Risk Center) so the
two never drift apart on which instruments are live or how they're
configured.
"""

from pulse.broker_config import load_broker_config
from pulse.live.engine import LiveInstrumentConfig
from pulse.risk.limits import RiskLimits
from pulse.strategy.costs import CostModel

BROKER_CONFIG = load_broker_config()
COST_MODEL = CostModel.from_broker_config(BROKER_CONFIG)
RISK_LIMITS = RiskLimits()

LIVE_INSTRUMENTS = (
    LiveInstrumentConfig(
        instrument="XAUUSD", yahoo_symbol="GC=F", broker_config=BROKER_CONFIG,
        cost_model=COST_MODEL, capital_independent=False, tz_name="Asia/Jerusalem",
        # Confirmed live via search_epic("Gold") against the real demo
        # API, 2026-11-15.
        capital_epic="GOLD",
    ),
    LiveInstrumentConfig(
        instrument="NSXUSD", yahoo_symbol="NQ=F", broker_config=BROKER_CONFIG,
        cost_model=COST_MODEL, capital_independent=True, tz_name="Asia/Jerusalem",
        # Confirmed live via search_epic("US100"), 2026-11-15.
        capital_epic="US100",
    ),
)
LIVE_INSTRUMENTS_BY_NAME = {c.instrument: c for c in LIVE_INSTRUMENTS}
