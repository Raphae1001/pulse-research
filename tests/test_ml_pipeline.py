from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pandas as pd

from pulse.broker_config import load_broker_config
from pulse.db.models import Candle, MacroEvent
from pulse.marketdata.aggregate import aggregate_range
from pulse.ml.pipeline import build_training_dataset
from pulse.risk.limits import RiskLimits
from pulse.strategy.costs import CostModel
from pulse.timeutil import utcnow

INSTRUMENT = "XAUUSD"
BROKER_CONFIG = load_broker_config()
COST_MODEL = CostModel.from_broker_config(BROKER_CONFIG)


def _m1_row(ts, price) -> dict:
    return {
        "instrument": INSTRUMENT, "timeframe": "M1", "ts": ts,
        "open_bid": Decimal(str(price)), "high_bid": Decimal(str(price)),
        "low_bid": Decimal(str(price)), "close_bid": Decimal(str(price)),
        "open_ask": None, "high_ask": None, "low_ask": None, "close_ask": None,
        "volume": Decimal("1"), "spread": None,
        "source": "test_seed", "source_version": "test", "ingested_at": utcnow(),
    }


def test_build_training_dataset_returns_row_aligned_labeled_candidates_and_features(session):
    """A full warm-up for every feature group (D1-timeframe EMA200
    alone needs ~200 CALENDAR DAYS of D1 bars) is impractical to seed
    in a unit test -- every candidate here is expected to get dropped
    by the completeness filter, same as a real early-history candidate
    would. This only proves the wiring (row alignment, no crash, and a
    consistent empty shape), not that a candidate survives; see
    `test_build_training_dataset_drops_rows_with_any_nan_feature`
    below for that.
    """
    now = utcnow()
    window_end = (now - timedelta(minutes=now.minute % 5, seconds=now.second,
                                   microseconds=now.microsecond)) - timedelta(minutes=10)
    window_start = window_end - timedelta(hours=20)
    event_ts = window_end - timedelta(hours=2)
    jump_ts = event_ts + timedelta(minutes=12)

    bars = pd.date_range(window_start, window_end, freq="5min")
    rows = [_m1_row(ts.to_pydatetime(), 2000.0 if ts < jump_ts else 2008.0) for ts in bars]
    session.execute(Candle.__table__.insert(), rows)
    session.add(
        MacroEvent(
            event_type="FOMC", occurred_at=event_ts, source="test", source_version="test",
            ingested_at=now,
        )
    )
    session.commit()

    start_date = window_start.date()
    end_date = window_end.date()
    aggregate_range(
        session, INSTRUMENT, start_date, end_date,
        timeframes=("M5", "M15", "H1", "H4", "D1"),
    )

    labeled, features = build_training_dataset(
        session, INSTRUMENT, start_date, end_date,
        broker_config=BROKER_CONFIG, cost_model=COST_MODEL, risk_limits=RiskLimits(),
    )

    assert len(labeled) == len(features)


def test_build_training_dataset_drops_rows_with_any_nan_feature(session, monkeypatch):
    now = utcnow()
    window_end = (now - timedelta(minutes=now.minute % 5, seconds=now.second,
                                   microseconds=now.microsecond)) - timedelta(minutes=10)
    window_start = window_end - timedelta(hours=20)
    event_ts = window_end - timedelta(hours=2)

    bars = pd.date_range(window_start, window_end, freq="5min")
    rows = [_m1_row(ts.to_pydatetime(), 2000.0) for ts in bars]
    session.execute(Candle.__table__.insert(), rows)
    session.add(
        MacroEvent(
            event_type="FOMC", occurred_at=event_ts, source="test", source_version="test",
            ingested_at=now,
        )
    )
    session.commit()

    start_date = window_start.date()
    end_date = window_end.date()
    aggregate_range(
        session, INSTRUMENT, start_date, end_date,
        timeframes=("M5", "M15", "H1", "H4", "D1"),
    )

    import pulse.ml.pipeline as pipeline_module

    real_build_feature_frame = pipeline_module.build_feature_frame

    def patched_build_feature_frame(trigger, **kwargs):
        frame = real_build_feature_frame(trigger, **kwargs)
        # Simulate half the candidates having an incomplete (NaN) row,
        # as an early-history candidate genuinely would.
        if not frame.empty:
            frame.loc[frame.index[: len(frame) // 2], "ctx_atr"] = float("nan")
        return frame

    monkeypatch.setattr(pipeline_module, "build_feature_frame", patched_build_feature_frame)

    labeled, features = build_training_dataset(
        session, INSTRUMENT, start_date, end_date,
        broker_config=BROKER_CONFIG, cost_model=COST_MODEL, risk_limits=RiskLimits(),
    )

    assert len(labeled) == len(features)
    assert not features.isna().any().any()


def test_build_training_dataset_drops_an_entirely_unobserved_feature_column(session, monkeypatch):
    """`ctx_spread` across a real histdata.com-sourced (bid-only, see
    Candle's own docstring) window is NaN for every single row -- a
    structurally absent feature, not a per-row warm-up gap, and must
    be dropped as a COLUMN rather than wiping out every candidate.
    """
    now = utcnow()
    window_end = (now - timedelta(minutes=now.minute % 5, seconds=now.second,
                                   microseconds=now.microsecond)) - timedelta(minutes=10)
    window_start = window_end - timedelta(hours=20)
    event_ts = window_end - timedelta(hours=2)

    bars = pd.date_range(window_start, window_end, freq="5min")
    rows = [_m1_row(ts.to_pydatetime(), 2000.0) for ts in bars]
    session.execute(Candle.__table__.insert(), rows)
    session.add(
        MacroEvent(
            event_type="FOMC", occurred_at=event_ts, source="test", source_version="test",
            ingested_at=now,
        )
    )
    session.commit()

    start_date = window_start.date()
    end_date = window_end.date()
    aggregate_range(
        session, INSTRUMENT, start_date, end_date,
        timeframes=("M5", "M15", "H1", "H4", "D1"),
    )

    import pulse.ml.pipeline as pipeline_module

    real_build_feature_frame = pipeline_module.build_feature_frame

    def patched_build_feature_frame(trigger, **kwargs):
        frame = real_build_feature_frame(trigger, **kwargs)
        if not frame.empty:
            frame["ctx_spread"] = float("nan")  # entirely unobserved, every row
        return frame

    monkeypatch.setattr(pipeline_module, "build_feature_frame", patched_build_feature_frame)

    labeled, features = build_training_dataset(
        session, INSTRUMENT, start_date, end_date,
        broker_config=BROKER_CONFIG, cost_model=COST_MODEL, risk_limits=RiskLimits(),
    )

    assert "ctx_spread" not in features.columns
    assert len(labeled) == len(features)


def test_build_training_dataset_is_empty_but_well_shaped_with_no_history(session):
    labeled, features = build_training_dataset(
        session, INSTRUMENT, datetime(2020, 1, 1, tzinfo=UTC).date(),
        datetime(2020, 1, 2, tzinfo=UTC).date(),
        broker_config=BROKER_CONFIG, cost_model=COST_MODEL, risk_limits=RiskLimits(),
    )
    assert labeled == []
    assert len(features) == 0
