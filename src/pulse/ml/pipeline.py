"""Assembles candidates, labels and features into one ready-to-validate
dataset for a date range -- the input of the threshold report and of
`scripts/train_shadow_model.py`. Deliberately thin: every real decision
(which strategies generate candidates, how a label is computed, which
features exist) stays in its own tested module; this just loads the right
timeframes from the DB and lines everything up on the same row order.
"""

import logging
from datetime import date, timedelta

import pandas as pd
from sqlalchemy.orm import Session

from pulse.broker_config import BrokerConfig
from pulse.marketdata.macro_calendar import load_macro_events
from pulse.ml.candidates import generate_all_candidates
from pulse.ml.features import build_feature_frame
from pulse.ml.labels import ExitVariant, LabeledCandidate, label_candidates
from pulse.risk.limits import RiskLimits
from pulse.strategy.cli import load_timeframe
from pulse.strategy.costs import CostModel

log = logging.getLogger("pulse.ml.pipeline")

TRIGGER_TF = "M5"
EXTRA_TIMEFRAMES = ("m15", "h1", "h4", "d1")  # "m5" is `trigger` itself, see build_feature_frame


DEFAULT_WARMUP_DAYS = 400  # comfortably covers D1 EMA200's 200 TRADING days


def build_training_dataset(
    session: Session,
    instrument: str,
    start: date,
    end: date,
    *,
    broker_config: BrokerConfig,
    cost_model: CostModel,
    risk_limits: RiskLimits,
    exit_variant: ExitVariant = "fixed_tp",
    breakeven_trigger_r: float = 1.0,
    warmup_days: int = DEFAULT_WARMUP_DAYS,
) -> tuple[list[LabeledCandidate], pd.DataFrame]:
    """Every ML candidate in `[start, end]`, labeled, with its
    point-in-time feature row -- the two returned values are row-aligned
    (`features.iloc[k]` <-> `candidates[k]`), exactly what
    `pulse.ml.validation` and `pulse.ml.threshold_report` expect.

    Market data is loaded from `warmup_days` before `start`, not from
    `start` itself: a D1-timeframe indicator like EMA200 needs ~200
    TRADING days (280+ calendar days) of its OWN history to produce a
    value at all, and without this, every candidate in the first ~9
    months of any `start` would be dropped as incomplete (found on the
    first real run over the newly-extended 2015+ history) even
    though the earlier data needed to warm it up now exists in the DB.
    Candidates themselves are still only generated and labeled within
    `[start, end]` -- only the FEATURE/INDICATOR history reaches back
    further.
    """
    load_start = start - timedelta(days=warmup_days)
    trigger_mid, trigger_spread = load_timeframe(session, instrument, TRIGGER_TF, load_start, end)
    filter_mid, _ = load_timeframe(session, instrument, "H1", load_start, end)
    if len(trigger_mid) < 2 or filter_mid.empty:
        return [], pd.DataFrame()

    timeframe_ohlc = {"m5": trigger_mid}
    for tf in EXTRA_TIMEFRAMES:
        mid, _ = load_timeframe(session, instrument, tf.upper(), load_start, end)
        timeframe_ohlc[tf] = mid

    macro_events = load_macro_events(session, load_start, end + timedelta(days=1))

    all_candidates = generate_all_candidates(trigger_mid, filter_mid, macro_events=macro_events)
    start_ts = pd.Timestamp(start, tz="UTC")
    candidates = [c for c in all_candidates if c.ts >= start_ts]
    labeled = label_candidates(
        candidates, trigger_mid, broker_config=broker_config, cost_model=cost_model,
        risk_limits=risk_limits, observed_spread=trigger_spread,
        exit_variant=exit_variant, breakeven_trigger_r=breakeven_trigger_r,
    )

    feature_frame = build_feature_frame(
        trigger_mid, timeframe_ohlc=timeframe_ohlc, macro_events=macro_events,
        observed_spread=trigger_spread,
    )
    features = feature_frame.loc[[c.candidate.ts for c in labeled]].reset_index(drop=True)

    # A column can be NaN for EVERY row in this date range -- e.g.
    # `ctx_spread` across a window imported from histdata.com's
    # bid-only CSV (no ask ever observed, see `Candle`'s own
    # docstring) -- which is not a warm-up gap, it is this feature
    # simply not existing for this run. Dropped as a column, same
    # convention `build_feature_frame` already uses for a timeframe
    # with no history at all ("its columns absent, not filled with
    # NaN"), rather than letting it silently disqualify every row below.
    all_nan_columns = features.columns[features.isna().all()]
    if len(all_nan_columns) > 0:
        log.info(
            "dropping %d feature column(s) entirely unobserved this window: %s",
            len(all_nan_columns), list(all_nan_columns),
        )
        features = features.drop(columns=all_nan_columns)

    # Some feature groups are only defined once their own rolling window
    # has warmed up (EMA200, the 500-bar volatility percentile, higher
    # timeframes with less history than M5...) -- a few of a candidate's
    # columns can be NaN this early, and most sklearn estimators (not
    # LightGBM, which handles NaN natively, but the point here is a fair
    # like-for-like comparison across all 3 model families) simply
    # reject that outright. Dropped, never imputed: a candidate with an
    # incomplete feature row genuinely has less information available
    # than one with a fully warmed-up history, so training on it as if
    # it didn't would be its own leak.
    complete = ~features.isna().any(axis=1)
    if (~complete).any():
        log.info(
            "dropping %d/%d candidate(s) with at least one NaN feature (warm-up)",
            int((~complete).sum()), len(features),
        )
    labeled = [c for c, keep in zip(labeled, complete, strict=True) if keep]
    features = features.loc[complete].reset_index(drop=True)
    return labeled, features
