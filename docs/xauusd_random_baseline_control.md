# Random-entry baseline control -- XAUUSD (2026-02-03 to 2026-11-03)

> Computed with real broker terms, which are not in this repository.

- 100 independent random draws per strategy, matched to that strategy's own raw test-period candidate count
- Same pipeline as the real backtest: same triple barrier, same risk engine, same incomplete-bar rejection, same cost model (figures below are GROSS, before any of that cost model is applied, since gross R is what the triple-barrier labeling alone determines)
- Expected under a correctly-wired pipeline: real gross expectancy centered inside the random distribution, not a clear outlier in the tail

## trend_pullback

- Raw test-period candidates (= random draw size): 10786
- Real gross expectancy: -0.0068R (379 executed trades)
- Random baseline: mean=-0.0679R, std=0.0530R across 100 draws
- Percentile rank of the real result in the random distribution: 87.0% (low = real result sits in the random distribution's left tail)

## breakout_retest

- Raw test-period candidates (= random draw size): 3499
- Real gross expectancy: -0.1273R (318 executed trades)
- Random baseline: mean=-0.0459R, std=0.0637R across 100 draws
- Percentile rank of the real result in the random distribution: 11.0% (low = real result sits in the random distribution's left tail)

## volatility_expansion

- Raw test-period candidates (= random draw size): 845
- Real gross expectancy: -0.0373R (277 executed trades)
- Random baseline: mean=-0.0342R, std=0.0781R across 100 draws
- Percentile rank of the real result in the random distribution: 45.0% (low = real result sits in the random distribution's left tail)

