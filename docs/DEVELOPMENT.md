# PULSE: developer guide

For the project overview and results, see the [README](../README.md). PULSE never places orders.

## Setup

Requirements: Docker, [uv](https://docs.astral.sh/uv/), make.

```sh
make env        # creates .env from .env.example; then replace change-me (3 places)
make install    # Python 3.12 dependencies
make up         # database, API and worker; the API applies the migrations
make test       # ruff check, then pytest against the pulse_test database
```

Create the single login (password and one-time code). There is no sign-up page:

```sh
uv run python -m pulse.auth.cli create-user --username <name>
```

## Layout

| Path | Contents |
|---|---|
| `src/pulse/marketdata/` | Import, aggregation, quality checks, live prices, macro calendar |
| `src/pulse/strategy/` | Indicators, the three rules, triple-barrier labelling, costs, backtest, trial registry |
| `src/pulse/risk/` | Deterministic limits, position size, trading hours and macro blackout |
| `src/pulse/ml/` | Features, models, purged walk-forward validation, model registry |
| `src/pulse/live/` | Paper trading engine |
| `src/pulse/demo/` | Historical replay used by `make demo` |
| `src/pulse/collectors/` | News and prediction markets, collected only |
| `src/pulse/api/`, `src/pulse/auth/`, `src/pulse/worker/` | API, login, scheduled jobs |
| `frontend/` | React web app, and the demo screens in `frontend/src/demo/` |
| `config/` | Fictitious broker terms: replace them with your own |

## Data

Free one-minute exports from HistData.com, saved as downloaded (bid prices only):

```sh
uv run python -m pulse.marketdata.cli import-csv --instrument XAUUSD \
    --source-dir data/raw/histdata/XAUUSD
uv run python -m pulse.marketdata.cli aggregate --instrument XAUUSD \
    --start 2023-01-01 --end 2026-11-04
uv run python -m pulse.marketdata.cli quality-report --instrument XAUUSD \
    --start 2023-01-01 --end 2026-11-04
```

`import` does the same from the Dukascopy feed, with bid and ask but much more slowly. Imports can
be run again safely: existing rows are kept, and Dukascopy bars are never overwritten.

## Design rules

- **Closed bars only.** Indicators never see a later bar. Higher timeframes are joined on the last
  bar that is fully closed.
- **Results in R, money in one place.** Strategies work in multiples of the amount risked; only
  `costs.py` converts to money.
- **Risk before everything.** Size is always the broker minimum, the stop is a fixed share of the
  margin, and no strategy or model can loosen a limit. Rejected signals keep their reason.
- **The stop-loss is active during the minimum holding time**; only take-profit and the time limit wait.
- **Models run in shadow mode.** They write a score next to a signal and change nothing.
- **No order can be sent.** `tests/test_no_broker_automation.py` and
  `tests/test_capital_com_read_only.py` fail if code that could do so appears.
- **Decimal for money, UTC for time**, and one migration for every model change.
