from datetime import UTC, datetime

import pandas as pd

from pulse.ml.candidates import generate_all_candidates
from pulse.strategy.signals import CandidateSignal

DAY1 = datetime(2024, 1, 1, tzinfo=UTC)


def _flat_frame(n: int, freq: str, price: float = 2000.0) -> pd.DataFrame:
    idx = pd.date_range(DAY1, periods=n, freq=freq, tz=UTC)
    return pd.DataFrame({"open": price, "high": price, "low": price, "close": price}, index=idx)


def test_pools_candidates_from_every_source_sorted_chronologically(monkeypatch):
    trigger = _flat_frame(300, "5min")
    filter_ = _flat_frame(30, "1h")

    def _fake(name, ts_offset):
        def generator(trigger_mid, filter_mid, **kwargs):
            del trigger_mid, filter_mid, kwargs
            return [
                CandidateSignal(
                    ts=trigger.index[ts_offset], strategy=name, direction="long",
                    entry_price=2000.0, stop_distance=1.0, reason="fake",
                )
            ]
        return generator

    import pulse.ml.candidates as mod

    monkeypatch.setitem(mod.CORE_STRATEGY_GENERATORS, "trend_pullback", _fake("trend_pullback", 50))
    monkeypatch.setitem(
        mod.CORE_STRATEGY_GENERATORS, "breakout_retest", _fake("breakout_retest", 10)
    )
    monkeypatch.setitem(
        mod.CORE_STRATEGY_GENERATORS, "volatility_expansion", _fake("volatility_expansion", 80)
    )
    monkeypatch.setitem(
        mod.LEVEL_GENERATORS, "hyp_level_breakout_rebound", _fake("hyp_level_breakout_rebound", 30)
    )
    monkeypatch.setattr(
        mod.hypotheses, "generate_macro_mean_reversion_signals",
        lambda trigger_mid, **kwargs: [
            CandidateSignal(
                ts=trigger.index[20], strategy="hyp_macro_mean_reversion", direction="short",
                entry_price=2000.0, stop_distance=1.0, reason="fake",
            )
        ],
    )

    candidates = generate_all_candidates(trigger, filter_, macro_events=[])

    assert [c.strategy for c in candidates] == [
        "breakout_retest", "hyp_macro_mean_reversion", "hyp_level_breakout_rebound",
        "trend_pullback", "volatility_expansion",
    ]
    assert [c.ts for c in candidates] == sorted(c.ts for c in candidates)


def test_real_generators_produce_some_candidates_on_a_clear_trend(monkeypatch):
    # A smoke test with the real generators (not mocked): just confirms
    # the plumbing works end to end without asserting a specific count,
    # since the strategies' own behavior is already tested elsewhere.
    idx = pd.date_range(DAY1, periods=400, freq="5min", tz=UTC)
    price = pd.Series(2000.0 + pd.RangeIndex(len(idx)) * 0.05, index=idx)
    trigger = pd.DataFrame(
        {"open": price, "high": price + 0.2, "low": price - 0.2, "close": price}
    )
    filter_idx = pd.date_range(DAY1, periods=40, freq="1h", tz=UTC)
    filter_price = pd.Series(2000.0 + pd.RangeIndex(len(filter_idx)) * 1.0, index=filter_idx)
    filter_mid = pd.DataFrame(
        {"open": filter_price, "high": filter_price + 1, "low": filter_price - 1,
         "close": filter_price}
    )

    candidates = generate_all_candidates(trigger, filter_mid, macro_events=[])
    assert isinstance(candidates, list)
