# XAUUSD real backtest -- XAUUSD (2023-01-01 to 2026-11-03)

> Published copy: the broker's name and amounts of money were removed. Results in R are unchanged.
> Computed with real broker terms, which are not in this repository.

- Trigger/filter timeframes: M5/H1
- Final held-out test period (never used for anything else): 2026-02-03 to 2026-11-03 (9 months)
- Walk-forward/validation period (pre-test, reported for context only, never used to tune anything -- no parameter optimization happened at all): 2023-01-01 to 2026-01-31
- Embargo: 2 days before the test period, dropped from both sides
- Risk limits, broker config, cost model: all defaults from the broker config and pulse.risk.limits.RiskLimits() -- no tuning
- Multiple-testing correction: 3 real trials on record for XAUUSD (Bonferroni: 5% false-positive budget split across them)

**Caveat**: no historical macro-event calendar exists yet, so the macro blackout constraint could not be enforced retroactively on this run (it is wired into the risk engine and will apply once the event collectors have real historical coverage) -- flagged here rather than silently skipped.

## trend_pullback

- Raw candidates: 10786
- Rejected: 10407
  - max_positions_per_day: 4498
  - stop_too_wide_for_min_size: 3617
  - daily_loss_locked: 1284
  - position_already_open: 912
  - outside_trading_hours: 90
  - insufficient_time_before_close: 4
  - incomplete_bar: 2
- Executed trades: 379

- Expectancy gross: -0.0068R
- Expectancy net before tax: -0.3350R
- Expectancy net after tax: -0.4728R
- 95% bootstrap CI (net after tax, R): [-0.6018, -0.3501]
- Profit factor (net after tax): 0.4868
- Max drawdown (R, net after tax): 180.9108
- Mean spread cost: 0.3159R/trade
- SL trades: 248 (0.0% within 2min, 28.2% within 5min -- trigger timeframe is M5, so an SL can never be detected faster than one full bar; 'within 2min' being ~0% is a resolution artifact, not a finding)
- Independent episodes: 292

### By year

- 2026: n=379, expectancy=-0.4728R

### By regime

- range: n=128, expectancy=-0.5367R
- trend: n=251, expectancy=-0.4402R

### Cost sensitivity (test period, fixed spread override)

- spread=$1.00: n=379, expectancy=-0.5278R net after tax
- spread=$1.50: n=379, expectancy=-0.7009R net after tax

### Porte A verdict

- **FAILED**
- trades: 379 (need >= 300)
- net expectancy: -0.4728R
- CI at 98.333% (corrected for 3 trials): [-0.6245, -0.3230]
  - FAIL: net expectancy is not positive

### Validation period (context only, not used for selection)

- n=2013, expectancy=-0.8206R net after tax

## breakout_retest

- Raw candidates: 3499
- Rejected: 3181
  - stop_too_wide_for_min_size: 1416
  - max_positions_per_day: 869
  - daily_loss_locked: 699
  - position_already_open: 178
  - outside_trading_hours: 15
  - insufficient_time_before_close: 4
- Executed trades: 318

- Expectancy gross: -0.1273R
- Expectancy net before tax: -0.3892R
- Expectancy net after tax: -0.5136R
- 95% bootstrap CI (net after tax, R): [-0.6397, -0.3825]
- Profit factor (net after tax): 0.4213
- Max drawdown (R, net after tax): 164.6800
- Mean spread cost: 0.2504R/trade
- SL trades: 222 (0.0% within 2min, 32.0% within 5min -- trigger timeframe is M5, so an SL can never be detected faster than one full bar; 'within 2min' being ~0% is a resolution artifact, not a finding)
- Independent episodes: 287

### By year

- 2026: n=318, expectancy=-0.5136R

### By regime

- trend: n=318, expectancy=-0.5136R

### Cost sensitivity (test period, fixed spread override)

- spread=$1.00: n=318, expectancy=-0.5917R net after tax
- spread=$1.50: n=318, expectancy=-0.7467R net after tax

### Porte A verdict

- **FAILED**
- trades: 318 (need >= 300)
- net expectancy: -0.5136R
- CI at 98.333% (corrected for 3 trials): [-0.6651, -0.3590]
  - FAIL: net expectancy is not positive

### Validation period (context only, not used for selection)

- n=1975, expectancy=-0.8423R net after tax

## volatility_expansion

- Raw candidates: 845
- Rejected: 568
  - stop_too_wide_for_min_size: 404
  - max_positions_per_day: 75
  - position_already_open: 40
  - daily_loss_locked: 36
  - outside_trading_hours: 9
  - incomplete_bar: 4
- Executed trades: 277

- Expectancy gross: -0.0373R
- Expectancy net before tax: -0.4202R
- Expectancy net after tax: -0.5535R
- 95% bootstrap CI (net after tax, R): [-0.7101, -0.3994]
- Profit factor (net after tax): 0.4695
- Max drawdown (R, net after tax): 156.2113
- Mean spread cost: 0.3685R/trade
- SL trades: 184 (0.0% within 2min, 38.6% within 5min -- trigger timeframe is M5, so an SL can never be detected faster than one full bar; 'within 2min' being ~0% is a resolution artifact, not a finding)
- Independent episodes: 254

### By year

- 2026: n=277, expectancy=-0.5535R

### By regime

- range: n=88, expectancy=-0.5465R
- trend: n=189, expectancy=-0.5567R

### Cost sensitivity (test period, fixed spread override)

- spread=$1.00: n=277, expectancy=-0.5951R net after tax
- spread=$1.50: n=277, expectancy=-0.7883R net after tax

### Porte A verdict

- **FAILED**
- trades: 277 (need >= 300)
- net expectancy: -0.5535R
- CI at 98.333% (corrected for 3 trials): [-0.7463, -0.3615]
  - FAIL: only 277 trades, need >= 300
  - FAIL: net expectancy is not positive

### Validation period (context only, not used for selection)

- n=1843, expectancy=-0.8163R net after tax

