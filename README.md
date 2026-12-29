# PULSE

**A research platform that tests whether intraday trading signals on gold (XAU/USD) survive real trading costs.**

> **Status: paper trading only. Not validated.**
> No strategy and no model in this repository has shown a positive net expectancy.
> PULSE is not profitable, does not predict the market, and never places orders.

![Risk Center screen of the demo: limits, position size and a rejected signal](docs/images/risk-center.png)

## The question

A signal can look convincing on a chart and still lose money once spread, slippage and tax
are paid. PULSE is built to answer that honestly: generate signals, price them with costs,
validate them without look-ahead, and report the result whether or not it is flattering.

## Results

All figures are in **R**, the amount risked per trade (−0.10 R means losing on average 10% of
the amount risked, per trade).

### Rule-based strategies

Validation period with fixed, unoptimised rules, 2023-01-01 to 2026-02-09, after costs and tax,
assuming an instant fill at the signal price
([report](docs/xauusd_risk_c5_report.md), in French).

| Strategy | Trades | Net expectancy |
|---|---|---|
| Trend Pullback | 1,962 | −0.167 R |
| Breakout & Retest | 1,881 | −0.179 R |
| Volatility Expansion | 1,745 | −0.160 R |

An earlier run on the holdout, under the first position-sizing rule, was worse: −0.47 R, −0.51 R and
−0.55 R per trade ([report](docs/xauusd_backtest_report.md)).

### Machine learning as a signal filter

384,508 labelled candidate signals, 2023-01-01 to 2026-02-14, five purged walk-forward folds
with a 2-day embargo. The candidates are a wider set than the three rules above: price-level and
macro-event setups are included. Five confidence thresholds per model
([report](docs/xauusd_threshold_report.md), in French).

| Model | Best result across thresholds | Verdict |
|---|---|---|
| Logistic regression (baseline) | −0.259 R | Rejected |
| LightGBM, calibrated | No trade selected: probability never exceeded 44.1% | Rejected |
| K-nearest neighbours (similar situations) | −0.145 R (3,395 selected signals) | Rejected |

Only **14.3%** of candidates reached take-profit; the others were stopped out or closed at
the time limit. ML figures count selected signals, which may overlap and are not limited by
the risk engine, so their confidence intervals are likely too narrow.

### Final holdout test

The least bad model (KNN, threshold 0.7) was chosen on validation data, then run once on a
nine-month holdout, 2026-02-17 to 2026-11-17 ([report](docs/xauusd_holdout_d8_report.md), in French).

| Selected signals | Reached take-profit | Net expectancy | 95% confidence interval |
|---|---|---|---|
| 488 | 30.5% | −0.046 R | [−0.134, +0.044] |

The interval includes zero, so no edge is demonstrated. **No model was promoted.** This was
the third and last use of that holdout window; the earlier two were for the rule-based
backtest and a macro-event hypothesis.

## Where the data comes from

| Data | Source | Used for |
|---|---|---|
| Gold minute bars, most of the history | [HistData.com](https://www.histdata.com) free export, bid prices only | Backtest and ML |
| Gold minute bars, part of 2026 | [Dukascopy](https://www.dukascopy.com) historical feed, bid and ask | Backtest and ML, and cross-check of HistData |
| Live prices | Capital.com demo API; Yahoo Finance futures (about 10 minutes delayed) as fallback | Paper trading |
| Macro event dates (FOMC, CPI, NFP, PCE, GDP) | Federal Reserve website and FRED | No new entries around announcements, ML features |
| News and prediction markets | GDELT and Polymarket | Collected only; no influence on signals |

Higher timeframes (5 minutes to 1 day) are computed from the minute bars. A data check run on
2026-11-07 found about 18% of expected minutes missing in 2023 and 5 to 7% in 2024 to 2026
([verification](docs/xauusd_pre_backtest_verification.md)); it also led to fixing a timezone
error in the HistData import. Market data files are not included in this repository.

All figures in this README are copied from the reports in [`docs/`](docs/), which record the
runs on that data. Those runs used the terms of a real broker. They are not published: the
broker files in [`config/`](config/) are fictitious, so a new run will not give exactly the same figures.

## Method

- **Point-in-time features.** Higher-timeframe values come only from closed bars.
- **Triple-barrier labelling**: take-profit, stop-loss or maximum holding time.
- **Costs in the backtest**: spread, slippage and tax.
- **Purged walk-forward validation** with an embargo for the ML models, to limit leakage between folds.
- **Trial registry.** Variants tested are recorded, so results can be corrected for multiple testing.
- **Pre-registration.** The [next round of experiments](docs/f_protocol.md) has its success
  criteria and stopping rule written down before any computation.

## Architecture

```mermaid
flowchart LR
    D[Market data<br/>historical and live] --> DB[(PostgreSQL)]
    DB --> S[Strategies<br/>candidate signals]
    S --> R[Deterministic<br/>risk engine]
    S -.-> M[ML scoring<br/>shadow mode only]
    R --> P[Paper trading]
    P --> DB
    DB --> A[FastAPI<br/>password + TOTP]
    A --> W[React web app]
```

The risk engine is independent from the models: a model can score a signal, but cannot
increase risk or approve a trade.

**Stack:** Python 3.12, FastAPI, SQLAlchemy, Alembic, PostgreSQL, pandas, scikit-learn,
LightGBM, React, TypeScript, Tailwind CSS, Docker Compose.

## What works today

| Area | State |
|---|---|
| Data import, aggregation and quality checks | Working |
| Backtest with costs, walk-forward, trial registry | Working |
| Risk engine: sizing, daily limits, macro blackout, forced exit before the daily close | Working |
| ML pipeline: features, three model families, threshold reports, model registry | Working, no model passes |
| Paper trading engine and web app (live view, signals, journal, performance, risk, system) | Built; live validation still to be done |
| Demo: one historical day replayed through the same strategies and risk checks (`make demo`) | Working |

**Automated checks** (2026-12-29): 555 backend tests and 13 frontend tests pass, and so do
`ruff check` and the TypeScript compiler. Older Python files are not formatted with `ruff format`
yet, so `make lint` still reports them. There are no end-to-end browser tests.

## Limitations

- One instrument studied in depth. Other instruments only had exploratory tests, not included here.
- Most of the history is bid-only, so the spread is assumed there rather than observed.
- The rule results assume an instant fill at the signal price. An execution delay was added to
  the engine later, and that report was not run again.
- The ML results are too optimistic, by an unmeasured amount: their simulation does not check the
  stop-loss on the entry bar, the first five minutes of a trade.
- A signal in the last half hour before the daily close can be carried to the next day,
  without overnight financing being charged. In live paper trading, a signal on the very last
  bar of the day also escapes the daily limits.
- The holdout was used three times and risk rules changed after the first use, so it is not
  a fully untouched test.
- Features use prices and the macro calendar only; no news or sentiment.
- The currency conversion rate is a fixed placeholder and the broker's FX markup is not measured.
- A backtest is not proof. Live execution conditions have not been validated.

## Roadmap

1. Check stop-losses from the entry bar, then re-run the validation reports. The holdout will not
   be used a fourth time.
2. Run the 12 [pre-registered tests](docs/f_protocol.md): four exit rules and three models on data
   from 2015, with a multiple-testing correction and a stopping rule.
3. Collect live paper trades and compare them with the backtest.
4. Add end-to-end tests.
5. Extend to a second instrument once its contract terms are available.

## Running it

### Demo

```sh
make demo        # then open http://localhost:15173 and click "Use demo login"
make demo-down   # remove it
```

It needs Docker, make, Python 3 and one file that is not in this repository: the free 2025
one-minute XAU/USD export (Generic ASCII) from
[HistData.com](https://www.histdata.com/download-free-forex-historical-data/?/ascii/1-minute-bar-quotes/xauusd/2025),
saved as `data/raw/histdata/XAUUSD/HISTDATA_COM_ASCII_XAUUSD_M12025.zip`.

The demo replays 7 May 2025 through the same strategies, risk checks and paper-trading code as
the live system, with a fictitious broker and account. That day was picked because it triggers
the daily limits: it says nothing about performance. The Backtest and Machine learning screens
show figures copied from the reports in [`docs/`](docs/). The demo has its own database and
ports, never reads `.env` and does not touch the main system.

### Full system

Requirements: Docker, [uv](https://docs.astral.sh/uv/), make, Node.js for the web app.

```sh
make env       # create .env, then set the database password
make install   # Python dependencies
make up        # database, API and worker
make test      # ruff check, then the backend tests
```

Web app setup is in [frontend/README.md](frontend/README.md); account creation, data import and
operations are in the [developer guide](docs/DEVELOPMENT.md). Several detailed reports and
the main web app are in French; the demo is in English.

## Disclaimer

Personal research project. Nothing here is financial advice.
