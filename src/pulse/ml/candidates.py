"""Every candidate the ML model will be trained to score -- one per M5
bar where an exploitable configuration exists, from the 3 rule-based
strategies, the pre-registered macro mean-reversion hypothesis, and
level breakouts/rebounds (`pulse.strategy.levels`). XAUUSD only: there
are no NSXUSD/WTIUSD contract specs yet.

Deliberately NOT risk-gated and NOT deduplicated by "only one position
at a time" the way `evaluate_candidates_with_risk` is -- a
meta-labeling dataset needs every candidate's own standalone
counterfactual outcome (`pulse.ml.labels`), not a simulation of real
sequential trading. Risk-Engine-specific facts a real signal would be
gated on (macro blackout, trading hours, how many positions are
already open) become FEATURES (`pulse.ml.features`) for the model to
learn from instead of exclusions from the training set.
"""

import pandas as pd

from pulse.strategy import hypotheses, levels, signals
from pulse.strategy.signals import CandidateSignal

CORE_STRATEGY_GENERATORS = {
    "trend_pullback": signals.generate_trend_pullback_signals,
    "breakout_retest": signals.generate_breakout_retest_signals,
    "volatility_expansion": signals.generate_volatility_expansion_signals,
}
LEVEL_GENERATORS = {
    "hyp_level_breakout_rebound": levels.generate_level_breakout_rebound_signals,
}


def generate_all_candidates(
    trigger_mid: pd.DataFrame, filter_mid: pd.DataFrame, *, macro_events: list
) -> list[CandidateSignal]:
    """Every ML candidate from `trigger_mid` (M5, mid OHLC) / `filter_mid`
    (H1), sorted chronologically. Each source's own generator decides
    whether and where it fires; this just pools all of them.
    """
    candidates: list[CandidateSignal] = []
    for generator in CORE_STRATEGY_GENERATORS.values():
        candidates += generator(trigger_mid, filter_mid)
    candidates += hypotheses.generate_macro_mean_reversion_signals(
        trigger_mid, macro_events=macro_events
    )
    for generator in LEVEL_GENERATORS.values():
        candidates += generator(trigger_mid, filter_mid)
    return sorted(candidates, key=lambda c: c.ts)
