"""Anti-bug control: a strategy with a real edge should beat a random
entry at the same frequency; one of pure noise should land close to it.
If a real strategy does *measurably worse* than random in gross R (i.e.
before any cost is applied), that is a signal something in signal
generation, direction handling, or execution timing is wrong -- gross
R has no reason to be biased against a null strategy.

Every random candidate goes through the exact same triple-barrier/risk
pipeline as a real one (`evaluate_candidates_with_risk`), so this
exercises the same machinery the real strategies run through, not a
separate, simplified check.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from pulse.strategy import indicators
from pulse.strategy.costs import Direction
from pulse.strategy.signals import CandidateSignal

ATR_PERIOD = 14


def generate_random_candidates(
    trigger_mid: pd.DataFrame, *, n: int, rng_seed: int, atr_period: int = ATR_PERIOD
) -> list[CandidateSignal]:
    """`n` candidates at uniformly random bars (no replacement) within
    `trigger_mid`, random long/short direction, stop distance from the
    bar's own ATR -- the same volatility-normalized 1R unit the real
    strategies use, not an arbitrary fixed value.
    """
    atr_series = indicators.atr(
        trigger_mid["high"], trigger_mid["low"], trigger_mid["close"], atr_period
    )
    valid = trigger_mid.index[atr_series.notna() & (atr_series > 0)]
    if n > len(valid):
        raise ValueError(f"not enough valid bars ({len(valid)}) to draw {n} candidates")

    rng = np.random.default_rng(rng_seed)
    chosen = rng.choice(len(valid), size=n, replace=False)
    chosen_ts = sorted(valid[chosen])
    directions: list[Direction] = list(
        rng.choice(["long", "short"], size=n)  # type: ignore[arg-type]
    )

    candidates = [
        CandidateSignal(
            ts=ts,
            strategy="random_baseline",
            direction=direction,
            entry_price=float(trigger_mid.loc[ts, "close"]),
            stop_distance=float(atr_series.loc[ts]),
            reason="random baseline control",
        )
        for ts, direction in zip(chosen_ts, directions, strict=True)
    ]
    return sorted(candidates, key=lambda c: c.ts)


@dataclass(frozen=True)
class BaselineDrawSummary:
    expectancy_r_gross: float
    trade_count: int


@dataclass(frozen=True)
class BaselineComparison:
    real_expectancy_r_gross: float
    draws: list[BaselineDrawSummary]

    @property
    def mean_gross(self) -> float:
        return sum(d.expectancy_r_gross for d in self.draws) / len(self.draws)

    @property
    def std_gross(self) -> float:
        mean = self.mean_gross
        var = sum((d.expectancy_r_gross - mean) ** 2 for d in self.draws) / len(self.draws)
        return var**0.5

    @property
    def percentile_rank(self) -> float:
        """What fraction of random draws did at least as badly (<=) as
        the real strategy's gross expectancy -- a low value means the
        real result sits in the random distribution's left tail,
        worth investigating; it is not itself proof of a bug.
        """
        below_or_equal = sum(
            1 for d in self.draws if d.expectancy_r_gross <= self.real_expectancy_r_gross
        )
        return below_or_equal / len(self.draws)
