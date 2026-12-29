"""Runs the real XAUUSD backtest (an actual evaluation, not engine
validation): all 3 strategies, default parameters only, over
2023-01-01 through the latest imported day, with the last 9 months held
out as a final test never used for anything else and a purged
walk-forward-style embargo at that one boundary.

    uv run python -m pulse.strategy.cli run-backtest --instrument XAUUSD \\
        --out docs/xauusd_backtest_report.md

No parameter tuning happens here (default settings only), so there is
nothing to *select* between a train and a validation fold -- everything
before the test is therefore one continuous period, run once, kept in the
report for context/robustness, never used to touch a single
setting before the real test-period run.
"""

import argparse
import calendar
from dataclasses import asdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pandas as pd
from sqlalchemy import select

from pulse.broker_config import BrokerConfig, load_broker_config
from pulse.db.models import Candle
from pulse.db.session import get_sessionmaker
from pulse.marketdata import macro_calendar
from pulse.marketdata.completeness import incomplete_mask, m1_bar_counts
from pulse.risk.limits import RiskLimits
from pulse.strategy import backtest, hypotheses, random_baseline, registry, signals
from pulse.strategy.costs import CostModel

INSTRUMENT_DEFAULT = "XAUUSD"
TRIGGER_TF = "M5"
FILTER_TF = "H1"
TEST_MONTHS = 9
EMBARGO_DAYS = 2  # >= max_bars (48 M5 bars = 4h) converted to calendar days, plus slack
PORTE_A_MIN_TRADES = 300
RNG_SEED = 20261107  # fixed, arbitrary, never re-rolled to chase a result

PRICE_COLS = [
    "open_bid", "high_bid", "low_bid", "close_bid",
    "open_ask", "high_ask", "low_ask", "close_ask",
]

STRATEGIES = ("trend_pullback", "breakout_retest", "volatility_expansion")

# Sensitivity scenarios on top of the primary (observed or default spread) run:
# a uniform, fixed spread throughout, regardless of what was observed.
COST_SENSITIVITY_USD = ("1.00", "1.50")


def months_before(d: date, months: int) -> date:
    month_index = d.month - 1 - months
    year = d.year + month_index // 12
    month = month_index % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def load_timeframe(session, instrument: str, timeframe: str, start: date, end: date):
    start_ts = datetime.combine(start, datetime.min.time())
    end_ts = datetime.combine(end + timedelta(days=1), datetime.min.time())
    rows = session.execute(
        select(Candle.ts, Candle.spread, *[getattr(Candle, c) for c in PRICE_COLS])
        .where(
            Candle.instrument == instrument,
            Candle.timeframe == timeframe,
            Candle.ts >= start_ts,
            Candle.ts < end_ts,
        )
        .order_by(Candle.ts)
    ).all()
    cols = ["ts", "spread", *PRICE_COLS]
    df = pd.DataFrame(rows, columns=cols)
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    df["spread"] = df["spread"].astype(float)
    for c in PRICE_COLS:
        df[c] = df[c].astype(float)
    df = df.set_index("ts")

    mid = signals.mid_ohlc(
        df["open_bid"], df["high_bid"], df["low_bid"], df["close_bid"],
        df["open_ask"], df["high_ask"], df["low_ask"], df["close_ask"],
    )
    return mid, df["spread"]


def split_candidates(
    candidates: list[signals.CandidateSignal], *, test_start: date, embargo_days: int
):
    """Partition by entry ts into (validation, test), dropping anything
    inside the embargo gap right before `test_start` from both -- the
    purged walk-forward principle applied at this one boundary.
    """
    test_start_ts = pd.Timestamp(datetime.combine(test_start, datetime.min.time()), tz="UTC")
    embargo_start_ts = test_start_ts - timedelta(days=embargo_days)
    validation = [c for c in candidates if c.ts < embargo_start_ts]
    test = [c for c in candidates if c.ts >= test_start_ts]
    return validation, test


def run_one(
    candidates: list[signals.CandidateSignal],
    trigger_mid: pd.DataFrame,
    *,
    strategy: str,
    cost_model: CostModel,
    broker_config: BrokerConfig,
    regime_by_bar: pd.Series,
    observed_spread: pd.Series | None,
    incomplete_bars: pd.Series,
    macro_events: list[datetime] | None = None,
) -> backtest.RiskAwareBacktestResult:
    return backtest.evaluate_candidates_with_risk(
        candidates,
        trigger_mid,
        strategy=strategy,
        cost_model=cost_model,
        broker_config=broker_config,
        risk_limits=RiskLimits(),
        regime_by_bar=regime_by_bar,
        observed_spread=observed_spread,
        incomplete_bars=incomplete_bars,
        macro_events=macro_events,
    )


def _metrics_summary(metrics: backtest.BacktestMetrics) -> dict:
    d = asdict(metrics)
    d.pop("by_year", None)
    d.pop("by_regime", None)
    return d


def _fmt_ci(ci: tuple[float, float]) -> str:
    return f"[{ci[0]:+.4f}, {ci[1]:+.4f}]"


def _fmt_profit_factor(pf: float | None) -> str:
    return f"{pf:.4f}" if pf is not None else "n/a (no losing trades)"


def _report_section(
    strategy: str,
    result: backtest.RiskAwareBacktestResult,
    metrics: backtest.BacktestMetrics,
    verdict: backtest.PorteAVerdict | None,
    sensitivity: dict[str, backtest.BacktestMetrics],
) -> list[str]:
    lines = [f"## {strategy}", ""]
    lines.append(f"- Raw candidates: {len(result.raw_signals)}")
    lines.append(f"- Rejected: {len(result.rejections)}")
    for reason, count in sorted(result.rejection_counts_by_reason.items(), key=lambda kv: -kv[1]):
        lines.append(f"  - {reason}: {count}")
    lines.append(f"- Executed trades: {len(result.trades)}")
    lines.append("")
    if metrics.trade_count == 0:
        lines.append("No trades executed on the test period -- no metrics to report.")
        lines.append("")
        return lines

    lines += [
        f"- Expectancy gross: {metrics.expectancy_r_gross:+.4f}R",
        f"- Expectancy net before tax: {metrics.expectancy_r_net_before_tax:+.4f}R",
        f"- Expectancy net after tax: {metrics.expectancy_r_net_after_tax:+.4f}R "
        f"({metrics.expectancy_ils_net_after_tax:+.2f} ILS/trade)",
        f"- 95% bootstrap CI (net after tax, R): "
        f"{_fmt_ci(metrics.bootstrap_ci_95_r_net_after_tax)}",
        f"- Profit factor (net after tax): "
        f"{_fmt_profit_factor(metrics.profit_factor_net_after_tax)}",
        f"- Max drawdown (R, net after tax): {metrics.max_drawdown_r_net_after_tax:.4f}",
        f"- Mean spread cost: {metrics.mean_spread_cost_r:.4f}R/trade",
        f"- SL trades: {metrics.sl_trade_count} "
        f"({metrics.sl_within_2min_pct * 100:.1f}% within 2min, "
        f"{metrics.sl_within_5min_pct * 100:.1f}% within 5min -- trigger timeframe is "
        f"{TRIGGER_TF}, so an SL can never be detected faster than one full bar; "
        f"'within 2min' being ~0% is a resolution artifact, not a finding)",
        f"- Independent episodes: {metrics.independent_episode_count}",
        "",
        "### By year",
        "",
    ]
    for year, gm in metrics.by_year.items():
        lines.append(
            f"- {year}: n={gm.trade_count}, expectancy={gm.expectancy_r_net:+.4f}R "
            f"({gm.expectancy_usd_net:+.2f} USD/trade)"
        )
    lines += ["", "### By regime", ""]
    for regime, gm in metrics.by_regime.items():
        lines.append(
            f"- {regime}: n={gm.trade_count}, expectancy={gm.expectancy_r_net:+.4f}R "
            f"({gm.expectancy_usd_net:+.2f} USD/trade)"
        )

    lines += ["", "### Cost sensitivity (test period, fixed spread override)", ""]
    for label, sm in sensitivity.items():
        lines.append(
            f"- spread=${label}: n={sm.trade_count}, "
            f"expectancy={sm.expectancy_r_net_after_tax:+.4f}R net after tax"
        )

    if verdict is not None:
        lines += ["", "### Porte A verdict", ""]
        lines.append(f"- **{'PASSED' if verdict.passed else 'FAILED'}**")
        lines.append(f"- trades: {verdict.trade_count} (need >= {verdict.min_trade_count})")
        lines.append(f"- net expectancy: {verdict.expectancy_r_net_after_tax:+.4f}R")
        lines.append(
            f"- CI at {verdict.confidence_level * 100:.3f}% "
            f"(corrected for {verdict.n_trials_corrected_for} trials): "
            f"{_fmt_ci(verdict.ci_corrected)}"
        )
        if verdict.reasons:
            for r in verdict.reasons:
                lines.append(f"  - FAIL: {r}")
    lines.append("")
    return lines


def run_backtest(instrument: str, out_path, write_trials: bool) -> str:
    broker_config = load_broker_config()
    base_cost_model = CostModel.from_broker_config(broker_config)

    with get_sessionmaker()() as session:
        start_ts = session.scalar(
            select(Candle.ts)
            .where(Candle.instrument == instrument, Candle.timeframe == "M1")
            .order_by(Candle.ts)
            .limit(1)
        )
        end_ts = session.scalar(
            select(Candle.ts)
            .where(Candle.instrument == instrument, Candle.timeframe == "M1")
            .order_by(Candle.ts.desc())
            .limit(1)
        )
        start = max(date(2023, 1, 1), start_ts.date())
        end = end_ts.date()
        test_start = months_before(end, TEST_MONTHS)

        trigger_mid, trigger_spread = load_timeframe(session, instrument, TRIGGER_TF, start, end)
        filter_mid, _ = load_timeframe(session, instrument, FILTER_TF, start, end)

        counts = m1_bar_counts(session, instrument, TRIGGER_TF, start, end)
        incomplete = incomplete_mask(counts, TRIGGER_TF)
        macro_events = macro_calendar.load_macro_events(session, start, end)

        regime_adx = backtest.adx_indicator(
            filter_mid["high"], filter_mid["low"], filter_mid["close"]
        )["adx"]
        regime_by_bar = signals.as_of_last_closed(regime_adx, trigger_mid.index)

        results_by_strategy = {}
        for strategy in STRATEGIES:
            generator = backtest._SIGNAL_GENERATORS[strategy]
            candidates = generator(trigger_mid, filter_mid)
            validation_candidates, test_candidates = split_candidates(
                candidates, test_start=test_start, embargo_days=EMBARGO_DAYS
            )

            validation_result = run_one(
                validation_candidates, trigger_mid,
                strategy=strategy, cost_model=base_cost_model, broker_config=broker_config,
                regime_by_bar=regime_by_bar, observed_spread=trigger_spread,
                incomplete_bars=incomplete, macro_events=macro_events,
            )
            validation_metrics = backtest.compute_metrics(
                validation_result.trades, rng_seed=RNG_SEED
            )

            test_result = run_one(
                test_candidates, trigger_mid,
                strategy=strategy, cost_model=base_cost_model, broker_config=broker_config,
                regime_by_bar=regime_by_bar, observed_spread=trigger_spread,
                incomplete_bars=incomplete, macro_events=macro_events,
            )
            test_metrics = backtest.compute_metrics(test_result.trades, rng_seed=RNG_SEED)

            sensitivity = {}
            for spread_usd in COST_SENSITIVITY_USD:
                variant_cost_model = CostModel(
                    default_spread_usd=Decimal(spread_usd),
                    slippage_usd=base_cost_model.slippage_usd,
                    usd_to_ils=base_cost_model.usd_to_ils,
                    usd_per_oz_per_usd_move=base_cost_model.usd_per_oz_per_usd_move,
                    tax_rate=base_cost_model.tax_rate,
                    fx_margin_pct=base_cost_model.fx_margin_pct,
                )
                variant_result = run_one(
                    test_candidates, trigger_mid,
                    strategy=strategy, cost_model=variant_cost_model, broker_config=broker_config,
                    regime_by_bar=regime_by_bar, observed_spread=None,
                    incomplete_bars=incomplete, macro_events=macro_events,
                )
                sensitivity[spread_usd] = backtest.compute_metrics(
                    variant_result.trades, rng_seed=RNG_SEED
                )

            results_by_strategy[strategy] = {
                "validation_result": validation_result,
                "validation_metrics": validation_metrics,
                "test_result": test_result,
                "test_metrics": test_metrics,
                "sensitivity": sensitivity,
            }

            validation_end = test_start - timedelta(days=EMBARGO_DAYS + 1)
            if write_trials:
                registry.record_trial(
                    session,
                    instrument=instrument,
                    strategy=strategy,
                    params={},  # default parameters only -- nothing tuned
                    cost_params={"default_spread_usd": str(base_cost_model.default_spread_usd)},
                    data_source="real",
                    train_start=start,
                    train_end=start,  # no train/select step: no optimization happened
                    validation_start=start,
                    validation_end=validation_end,
                    test_start=test_start,
                    test_end=end,
                    rng_seed=RNG_SEED,
                    validation_metrics=_metrics_summary(validation_metrics),
                    test_metrics=_metrics_summary(test_metrics),
                )
        session.commit()

        n_trials = (
            registry.count_trials(session, instrument=instrument, data_source="real")
            if write_trials
            else len(STRATEGIES)
        )

    lines = [
        f"# Real backtest -- {instrument} ({start} to {end})",
        "",
        f"- Trigger/filter timeframes: {TRIGGER_TF}/{FILTER_TF}",
        f"- Final held-out test period (never used for anything else): "
        f"{test_start} to {end} ({TEST_MONTHS} months)",
        f"- Walk-forward/validation period (pre-test, reported for context only, "
        f"never used to tune anything -- no parameter optimization happened at all): "
        f"{start} to {test_start - timedelta(days=EMBARGO_DAYS + 1)}",
        f"- Embargo: {EMBARGO_DAYS} days before the test period, dropped from both sides",
        "- Risk limits, broker config, cost model: all defaults from "
        "config/broker_example.yaml and pulse.risk.limits.RiskLimits() -- no tuning",
        f"- Multiple-testing correction: {n_trials} real trials on record for {instrument} "
        "(Bonferroni: 5% false-positive budget split across them)",
        f"- Macro blackout: {len(macro_events)} real event timestamp(s) loaded "
        "(pulse.marketdata.macro_calendar) and enforced on this run.",
        "",
    ]
    if not macro_events:
        lines += [
            "**Caveat**: zero macro events loaded -- the blackout constraint is a no-op on "
            "this run, not because it is disabled, but because nothing has been imported yet "
            "(run `pulse.marketdata.cli import-macro-events`).",
            "",
        ]

    for strategy in STRATEGIES:
        r = results_by_strategy[strategy]
        verdict = backtest.evaluate_porte_a(
            r["test_result"].trades,
            r["test_metrics"],
            n_trials=n_trials,
            rng_seed=RNG_SEED,
            min_trade_count=PORTE_A_MIN_TRADES,
        )
        lines += _report_section(
            strategy, r["test_result"], r["test_metrics"], verdict, r["sensitivity"]
        )
        lines += [
            "### Validation period (context only, not used for selection)",
            "",
            f"- n={r['validation_metrics'].trade_count}, "
            f"expectancy={r['validation_metrics'].expectancy_r_net_after_tax:+.4f}R net after tax",
            "",
        ]

    text = "\n".join(lines) + "\n"
    if out_path:
        out_path.write_text(text)
    return text


def _risk_check_section(
    strategy: str,
    result: backtest.RiskAwareBacktestResult,
    metrics: backtest.BacktestMetrics,
) -> list[str]:
    lines = [f"## {strategy}", ""]
    n_raw = len(result.raw_signals)
    n_rejected = len(result.rejections)
    rejection_rate = n_rejected / n_raw if n_raw else 0.0
    lines.append(f"- Candidats bruts: {n_raw}")
    lines.append(f"- Rejetes: {n_rejected} ({rejection_rate * 100:.1f}%)")
    for reason, count in sorted(result.rejection_counts_by_reason.items(), key=lambda kv: -kv[1]):
        lines.append(f"  - {reason}: {count}")
    lines.append(f"- Trades executes: {len(result.trades)}")
    lines.append("")
    if metrics.trade_count == 0:
        lines.append("Aucun trade execute sur la periode -- rien a rapporter.")
        lines.append("")
        return lines

    lines += [
        f"- Taux de reussite (net apres couts): {metrics.win_rate_net_after_tax * 100:.1f}%",
        f"- Esperance nette (apres taxe): {metrics.expectancy_r_net_after_tax:+.4f}R "
        f"({metrics.expectancy_ils_net_after_tax:+.2f} ILS/trade)",
        f"- Part du spread en R: {metrics.mean_spread_cost_r:.4f}R/trade",
        f"- Probabilite Monte Carlo de perdre {RiskLimits().daily_loss_pause_ils} ILS sur "
        f"300 trades: {metrics.monte_carlo_ruin_probability * 100:.1f}%",
        "",
    ]
    return lines


def run_risk_check_c5(instrument: str, out_path, write_trials: bool) -> str:
    """Re-evaluates the 3 rule-based strategies under the "mise" risk
    framework (risk in % of the margin posted, the default of
    `RiskLimits()`): rejection rate, spread cost in R, win rate, net
    expectancy, Monte Carlo probability of losing `daily_loss_pause_ils`
    over 300 trades. The report itself is written in French.

    Validation period ONLY -- the 9-month holdout is never loaded here,
    let alone evaluated (same discipline as `run_hypotheses`): its last
    use was reserved for the final ML model, and this is a diagnostic
    check of the risk framework, not a new Porte A attempt. Each strategy
    still counts as a new real trial (`write_trials`, the default): every
    variant tested is recorded and counts in the multiple-testing
    correction, even when it never touches the holdout.
    """
    broker_config = load_broker_config()
    cost_model = CostModel.from_broker_config(broker_config)
    risk_limits = RiskLimits()

    with get_sessionmaker()() as session:
        start_ts = session.scalar(
            select(Candle.ts)
            .where(Candle.instrument == instrument, Candle.timeframe == "M1")
            .order_by(Candle.ts)
            .limit(1)
        )
        end_ts = session.scalar(
            select(Candle.ts)
            .where(Candle.instrument == instrument, Candle.timeframe == "M1")
            .order_by(Candle.ts.desc())
            .limit(1)
        )
        start = max(date(2023, 1, 1), start_ts.date())
        end = end_ts.date()
        test_start = months_before(end, TEST_MONTHS)
        validation_end = test_start - timedelta(days=EMBARGO_DAYS + 1)

        trigger_mid, trigger_spread = load_timeframe(
            session, instrument, TRIGGER_TF, start, validation_end
        )
        filter_mid, _ = load_timeframe(session, instrument, FILTER_TF, start, validation_end)
        counts = m1_bar_counts(session, instrument, TRIGGER_TF, start, validation_end)
        incomplete = incomplete_mask(counts, TRIGGER_TF)
        macro_events = macro_calendar.load_macro_events(session, start, validation_end)

        regime_adx = backtest.adx_indicator(
            filter_mid["high"], filter_mid["low"], filter_mid["close"]
        )["adx"]
        regime_by_bar = signals.as_of_last_closed(regime_adx, trigger_mid.index)

        results_by_strategy: dict[str, tuple] = {}
        for strategy in STRATEGIES:
            generator = backtest._SIGNAL_GENERATORS[strategy]
            candidates = generator(trigger_mid, filter_mid)
            result = run_one(
                candidates, trigger_mid,
                strategy=strategy, cost_model=cost_model, broker_config=broker_config,
                regime_by_bar=regime_by_bar, observed_spread=trigger_spread,
                incomplete_bars=incomplete, macro_events=macro_events,
            )
            metrics = backtest.compute_metrics(
                result.trades, rng_seed=RNG_SEED,
                monte_carlo_loss_threshold_ils=float(risk_limits.daily_loss_pause_ils),
            )
            results_by_strategy[strategy] = (result, metrics)

            if write_trials:
                registry.record_trial(
                    session,
                    instrument=instrument,
                    strategy=strategy,
                    params={},
                    cost_params={
                        "risk_framework": "mise_2026_11_12",
                        "stop_pct_of_margin": str(risk_limits.stop_pct_of_margin),
                        "take_profit_r": str(risk_limits.take_profit_r),
                    },
                    data_source="real",
                    train_start=start,
                    train_end=start,
                    validation_start=start,
                    validation_end=validation_end,
                    # Metadata only: the 9-month holdout itself is never
                    # loaded or evaluated by this run (see docstring).
                    test_start=test_start,
                    test_end=end,
                    rng_seed=RNG_SEED,
                    validation_metrics=_metrics_summary(metrics),
                    test_metrics=None,
                )
        if write_trials:
            session.commit()

        n_trials = registry.count_trials(session, instrument=instrument, data_source="real")

    lines = [
        f"# Controle du nouveau cadre de risque \"mise\" -- {instrument} "
        f"({start} to {validation_end})",
        "",
        "- **Periode de validation uniquement** -- le holdout de 9 mois "
        f"({test_start} to {end}) n'est ni charge ni evalue ici ; ceci n'est PAS une "
        "tentative de Porte A, seulement un controle diagnostique de l'effet du nouveau "
        "cadre de risque sur le rejet/spread/reussite/esperance/Monte-Carlo.",
        f"- Stop = {risk_limits.stop_pct_of_margin * 100:.0f}% de la marge, "
        f"TP = {risk_limits.take_profit_r}x le stop, taille = toujours la taille minimale "
        "du courtier.",
        f"- Seuil Monte Carlo: perte cumulee >= {risk_limits.daily_loss_pause_ils} ILS "
        "sur 300 trades resample avec remise depuis l'echantillon observe.",
        f"- {n_trials} essais reels au total pour {instrument} "
        f"({'ecrits ce run' if write_trials else 'dry run -- rien ecrit'}) -- "
        "chaque strategie ci-dessous en ajoute un, meme sans toucher au holdout.",
        "",
    ]
    for strategy in STRATEGIES:
        result, metrics = results_by_strategy[strategy]
        lines += _risk_check_section(strategy, result, metrics)

    text = "\n".join(lines) + "\n"
    if out_path:
        out_path.write_text(text)
    return text


RANDOM_BASELINE_DRAWS = 100


def run_random_baseline(instrument: str, out_path) -> str:
    """Anti-bug control (see pulse.strategy.random_baseline): for each
    strategy, draw `RANDOM_BASELINE_DRAWS` random-entry controls at
    that strategy's own test-period candidate frequency, through the
    exact same pipeline, and compare gross R expectancy. Read-only --
    never writes to the trial registry.
    """
    broker_config = load_broker_config()
    base_cost_model = CostModel.from_broker_config(broker_config)

    with get_sessionmaker()() as session:
        start_ts = session.scalar(
            select(Candle.ts)
            .where(Candle.instrument == instrument, Candle.timeframe == "M1")
            .order_by(Candle.ts)
            .limit(1)
        )
        end_ts = session.scalar(
            select(Candle.ts)
            .where(Candle.instrument == instrument, Candle.timeframe == "M1")
            .order_by(Candle.ts.desc())
            .limit(1)
        )
        start = max(date(2023, 1, 1), start_ts.date())
        end = end_ts.date()
        test_start = months_before(end, TEST_MONTHS)
        test_start_pd = pd.Timestamp(datetime.combine(test_start, datetime.min.time()), tz="UTC")

        trigger_mid, trigger_spread = load_timeframe(session, instrument, TRIGGER_TF, start, end)
        filter_mid, _ = load_timeframe(session, instrument, FILTER_TF, start, end)
        trigger_mid_test = trigger_mid[trigger_mid.index >= test_start_pd]

        counts = m1_bar_counts(session, instrument, TRIGGER_TF, start, end)
        incomplete = incomplete_mask(counts, TRIGGER_TF)
        macro_events = macro_calendar.load_macro_events(session, start, end)

        regime_adx = backtest.adx_indicator(
            filter_mid["high"], filter_mid["low"], filter_mid["close"]
        )["adx"]
        regime_by_bar = signals.as_of_last_closed(regime_adx, trigger_mid.index)

        lines = [
            f"# Random-entry baseline control -- {instrument} ({test_start} to {end})",
            "",
            f"- {RANDOM_BASELINE_DRAWS} independent random draws per strategy, matched to that "
            "strategy's own raw test-period candidate count",
            "- Same pipeline as the real backtest: same triple barrier, same risk engine, "
            "same incomplete-bar rejection, same cost model (figures below are GROSS, "
            "before any of that cost model is applied, since gross R is what the "
            "triple-barrier labeling alone determines)",
            "- Expected under a correctly-wired pipeline: real gross expectancy centered "
            "inside the random distribution, not a clear outlier in the tail",
            "",
        ]

        for strategy in STRATEGIES:
            generator = backtest._SIGNAL_GENERATORS[strategy]
            candidates = generator(trigger_mid, filter_mid)
            _, test_candidates = split_candidates(
                candidates, test_start=test_start, embargo_days=EMBARGO_DAYS
            )
            n = len(test_candidates)

            real_result = run_one(
                test_candidates, trigger_mid,
                strategy=strategy, cost_model=base_cost_model, broker_config=broker_config,
                regime_by_bar=regime_by_bar, observed_spread=trigger_spread,
                incomplete_bars=incomplete, macro_events=macro_events,
            )
            real_metrics = backtest.compute_metrics(real_result.trades, rng_seed=RNG_SEED)

            draws = []
            for draw in range(RANDOM_BASELINE_DRAWS):
                random_candidates = random_baseline.generate_random_candidates(
                    trigger_mid_test, n=n, rng_seed=RNG_SEED + draw
                )
                draw_result = run_one(
                    random_candidates, trigger_mid,
                    strategy="random_baseline", cost_model=base_cost_model,
                    broker_config=broker_config, regime_by_bar=regime_by_bar,
                    observed_spread=trigger_spread, incomplete_bars=incomplete,
                    macro_events=macro_events,
                )
                draw_metrics = backtest.compute_metrics(draw_result.trades, rng_seed=RNG_SEED)
                draws.append(
                    random_baseline.BaselineDrawSummary(
                        expectancy_r_gross=draw_metrics.expectancy_r_gross,
                        trade_count=draw_metrics.trade_count,
                    )
                )

            comparison = random_baseline.BaselineComparison(
                real_expectancy_r_gross=real_metrics.expectancy_r_gross, draws=draws
            )
            lines += [
                f"## {strategy}",
                "",
                f"- Raw test-period candidates (= random draw size): {n}",
                f"- Real gross expectancy: {real_metrics.expectancy_r_gross:+.4f}R "
                f"({real_metrics.trade_count} executed trades)",
                f"- Random baseline: mean={comparison.mean_gross:+.4f}R, "
                f"std={comparison.std_gross:.4f}R across {RANDOM_BASELINE_DRAWS} draws",
                f"- Percentile rank of the real result in the random distribution: "
                f"{comparison.percentile_rank * 100:.1f}% "
                "(low = real result sits in the random distribution's left tail)",
                "",
            ]

    text = "\n".join(lines) + "\n"
    if out_path:
        out_path.write_text(text)
    return text


HYPOTHESIS_TRIGGER_TF = "M5"
HYPOTHESIS_FILTER_TF = "H1"
HYPOTHESIS_C_TRIGGER_TF = "H1"
HYPOTHESIS_C_FILTER_TF = "H4"


def _gross_breakdown(trades: list[backtest.Trade], key) -> dict:
    groups: dict = {}
    for t in trades:
        groups.setdefault(key(t), []).append(t.r_multiple_gross)
    return {
        k: {"n": len(v), "mean_gross_r": sum(v) / len(v)}
        for k, v in sorted(groups.items(), key=lambda kv: str(kv[0]))
    }


def _hypothesis_report_section(
    label: str,
    result: backtest.RiskAwareBacktestResult,
    metrics: backtest.BacktestMetrics,
) -> list[str]:
    trades = result.trades
    lines = [f"## {label}", "", f"- Raw candidates: {len(result.raw_signals)}"]
    for reason, count in sorted(result.rejection_counts_by_reason.items(), key=lambda kv: -kv[1]):
        lines.append(f"  - rejected ({reason}): {count}")
    lines.append(f"- Trades: {len(trades)}")
    if not trades:
        lines += ["- No trades on the validation period -- nothing to report.", ""]
        return lines

    gross_r = [t.r_multiple_gross for t in trades]
    ci = backtest.bootstrap_ci(gross_r, rng_seed=RNG_SEED)
    lines += [
        f"- Gross edge: {metrics.expectancy_r_gross:+.4f}R, "
        f"95% bootstrap CI: [{ci[0]:+.4f}, {ci[1]:+.4f}]",
        "",
        "### Stability by year (gross R)",
        "",
    ]
    for year, g in _gross_breakdown(trades, lambda t: t.ts.year).items():
        lines.append(f"- {year}: n={g['n']}, mean gross={g['mean_gross_r']:+.4f}R")
    lines += ["", "### Stability by regime (gross R)", ""]
    for regime, g in _gross_breakdown(trades, lambda t: t.regime).items():
        lines.append(f"- {regime}: n={g['n']}, mean gross={g['mean_gross_r']:+.4f}R")
    lines += [
        "",
        "### After costs (for context -- gross edge above is the primary question)",
        "",
        f"- Net expectancy after tax: {metrics.expectancy_r_net_after_tax:+.4f}R",
        f"- Mean spread cost: {metrics.mean_spread_cost_r:.4f}R/trade",
        f"- Profit factor (net after tax): "
        f"{_fmt_profit_factor(metrics.profit_factor_net_after_tax)}",
        "",
    ]
    return lines


def run_hypotheses(instrument: str, out_path, write_trials: bool) -> str:
    """The 6 pre-registered edge hypotheses (see
    pulse.strategy.hypotheses): capital-independent, validation period only
    -- the held-out test period is never even loaded here, let alone
    evaluated. Each hypothesis's rule and parameters were fixed in code
    before this ever ran against real data; recording each as a real trial
    here is the immutable log of that, not the pre-registration act itself.
    """
    broker_config = load_broker_config()
    cost_model = CostModel.from_broker_config(broker_config)

    with get_sessionmaker()() as session:
        start_ts = session.scalar(
            select(Candle.ts)
            .where(Candle.instrument == instrument, Candle.timeframe == "M1")
            .order_by(Candle.ts)
            .limit(1)
        )
        end_ts = session.scalar(
            select(Candle.ts)
            .where(Candle.instrument == instrument, Candle.timeframe == "M1")
            .order_by(Candle.ts.desc())
            .limit(1)
        )
        start = max(date(2023, 1, 1), start_ts.date())
        end = end_ts.date()
        test_start = months_before(end, TEST_MONTHS)
        validation_end = test_start - timedelta(days=EMBARGO_DAYS + 1)

        # M5/H1 data for (a), (b), (d), (e), (f) -- restricted to the
        # validation period only, never the held-out 9 months.
        m5_mid, m5_spread = load_timeframe(
            session, instrument, HYPOTHESIS_TRIGGER_TF, start, validation_end
        )
        h1_filter_mid, _ = load_timeframe(
            session, instrument, HYPOTHESIS_FILTER_TF, start, validation_end
        )
        m5_counts = m1_bar_counts(session, instrument, HYPOTHESIS_TRIGGER_TF, start, validation_end)
        m5_incomplete = incomplete_mask(m5_counts, HYPOTHESIS_TRIGGER_TF)
        m5_regime_adx = backtest.adx_indicator(
            h1_filter_mid["high"], h1_filter_mid["low"], h1_filter_mid["close"]
        )["adx"]
        m5_regime_by_bar = signals.as_of_last_closed(m5_regime_adx, m5_mid.index)
        macro_events = macro_calendar.load_macro_events(session, start, validation_end)

        # H1/H4 data for (c) -- the 3 rule-based strategies re-run one
        # timeframe up.
        h1_mid, h1_spread = load_timeframe(
            session, instrument, HYPOTHESIS_C_TRIGGER_TF, start, validation_end
        )
        h4_filter_mid, _ = load_timeframe(
            session, instrument, HYPOTHESIS_C_FILTER_TF, start, validation_end
        )
        h1_counts = m1_bar_counts(
            session, instrument, HYPOTHESIS_C_TRIGGER_TF, start, validation_end
        )
        h1_incomplete = incomplete_mask(h1_counts, HYPOTHESIS_C_TRIGGER_TF)
        h1_regime_adx = backtest.adx_indicator(
            h4_filter_mid["high"], h4_filter_mid["low"], h4_filter_mid["close"]
        )["adx"]
        h1_regime_by_bar = signals.as_of_last_closed(h1_regime_adx, h1_mid.index)

        runs: dict[str, backtest.RiskAwareBacktestResult] = {}

        for label, generator_kwargs in (
            ("hyp_london_open_momentum", {}),
            ("hyp_new_york_open_momentum", {}),
            ("hyp_macro_drift", {"macro_events": macro_events}),
            ("hyp_asian_range_mean_reversion", {}),
            ("hyp_weekend_gap_fade", {}),
        ):
            generator = hypotheses.HYPOTHESIS_GENERATORS[label]
            candidates = generator(m5_mid, h1_filter_mid, **generator_kwargs)
            runs[label] = backtest.evaluate_candidates_with_risk(
                candidates,
                m5_mid,
                strategy=label,
                cost_model=cost_model,
                broker_config=broker_config,
                risk_limits=RiskLimits(),
                regime_by_bar=m5_regime_by_bar,
                observed_spread=m5_spread,
                incomplete_bars=m5_incomplete,
                macro_events=macro_events,
                capital_independent=True,
            )

        for strategy in STRATEGIES:
            label = f"{strategy}_h1h4"
            generator = backtest._SIGNAL_GENERATORS[strategy]
            candidates = generator(h1_mid, h4_filter_mid)
            runs[label] = backtest.evaluate_candidates_with_risk(
                candidates,
                h1_mid,
                strategy=label,
                cost_model=cost_model,
                broker_config=broker_config,
                risk_limits=RiskLimits(),
                regime_by_bar=h1_regime_by_bar,
                observed_spread=h1_spread,
                incomplete_bars=h1_incomplete,
                macro_events=macro_events,
                capital_independent=True,
            )

        metrics_by_label = {
            label: backtest.compute_metrics(result.trades, rng_seed=RNG_SEED)
            for label, result in runs.items()
        }

        if write_trials:
            for label in runs:
                registry.record_trial(
                    session,
                    instrument=instrument,
                    strategy=label,
                    params={},
                    cost_params={"capital_independent": True},
                    data_source="real",
                    train_start=start,
                    train_end=start,
                    validation_start=start,
                    validation_end=validation_end,
                    test_start=test_start,
                    test_end=end,
                    rng_seed=RNG_SEED,
                    validation_metrics=_metrics_summary(metrics_by_label[label]),
                    test_metrics=None,
                )
            session.commit()

        n_trials = registry.count_trials(session, instrument=instrument, data_source="real")

    lines = [
        f"# Edge hypotheses -- {instrument}, validation period only",
        "",
        f"- Validation period (held-out test period never loaded): {start} to {validation_end}",
        "- Capital-independent: no minimum-size rejection, no capital-relative daily loss lock "
        "-- every other constraint (1 position, daily cap, no overnight, macro blackout, "
        "minimum hold, incomplete-bar rejection) applies",
        "- No parameter optimization: every threshold was fixed in code before this ran "
        "(pulse.strategy.hypotheses)",
        f"- {n_trials} real trials now on record for {instrument} "
        f"({'written this run' if write_trials else 'dry run -- nothing written'})",
        "",
    ]
    if instrument != "XAUUSD":
        lines += [
            f"**Caveat**: broker config/cost model used here is config/broker_example.yaml -- "
            f"XAUUSD terms, not real {instrument} specs (none available "
            "yet). Net/cost figures below are illustrative only. Gross R itself doesn't depend "
            "on position size or spread at all, so those numbers are unaffected -- the one way "
            "this placeholder could still shift gross results is the trading-hours/overnight-"
            "cutoff window, which decides which candidates are accepted at all.",
            "",
    ]
    for label, result in runs.items():
        lines += _hypothesis_report_section(label, result, metrics_by_label[label])

    text = "\n".join(lines) + "\n"
    if out_path:
        out_path.write_text(text)
    return text


H1_ONLY_FILTER_TF = "H4"


def run_hypotheses_h1_only(instrument: str, out_path, write_trials: bool) -> str:
    """Same methodology as `run_hypotheses`, for an instrument
    whose only history is natively H1 (no M1 to derive M5/M15 from --
    see `pulse.marketdata.yahoo_importer`). Only hypotheses that don't
    assume sub-hourly precision run: (c) the 3 rule-based strategies at
    H1/H4, (e) Asian-range mean reversion (session-hour-window logic is
    granularity-agnostic), and (f) weekend gap fade (also granularity-
    agnostic). (a) London/(b) New York open momentum and (d) macro
    drift are skipped outright -- their entry windows (a 30min session
    open, a 20min post-event delay) are shorter than one H1 bar, so
    there is no honest way to compute them from H1 data; running them
    anyway would silently misrepresent what they are.

    `incomplete_bars` is not applied here: the M1-minute-count-based
    completeness check (`pulse.marketdata.completeness`) has no meaning
    for a timeframe with no M1 underneath it at all.
    """
    broker_config = load_broker_config()
    cost_model = CostModel.from_broker_config(broker_config)

    with get_sessionmaker()() as session:
        start_ts = session.scalar(
            select(Candle.ts)
            .where(Candle.instrument == instrument, Candle.timeframe == "H1")
            .order_by(Candle.ts)
            .limit(1)
        )
        end_ts = session.scalar(
            select(Candle.ts)
            .where(Candle.instrument == instrument, Candle.timeframe == "H1")
            .order_by(Candle.ts.desc())
            .limit(1)
        )
        start = start_ts.date()
        end = end_ts.date()
        test_start = months_before(end, TEST_MONTHS)
        validation_end = test_start - timedelta(days=EMBARGO_DAYS + 1)

        h1_mid, h1_spread = load_timeframe(session, instrument, "H1", start, validation_end)
        h4_filter_mid, _ = load_timeframe(
            session, instrument, H1_ONLY_FILTER_TF, start, validation_end
        )
        regime_adx = backtest.adx_indicator(
            h4_filter_mid["high"], h4_filter_mid["low"], h4_filter_mid["close"]
        )["adx"]
        regime_by_bar = signals.as_of_last_closed(regime_adx, h1_mid.index)
        macro_events = macro_calendar.load_macro_events(session, start, validation_end)

        runs: dict[str, backtest.RiskAwareBacktestResult] = {}

        for label, generator_kwargs in (
            ("hyp_asian_range_mean_reversion", {}),
            ("hyp_weekend_gap_fade", {}),
        ):
            generator = hypotheses.HYPOTHESIS_GENERATORS[label]
            candidates = generator(h1_mid, h4_filter_mid, **generator_kwargs)
            runs[f"{label}_h1"] = backtest.evaluate_candidates_with_risk(
                candidates,
                h1_mid,
                strategy=f"{label}_h1",
                cost_model=cost_model,
                broker_config=broker_config,
                risk_limits=RiskLimits(),
                regime_by_bar=regime_by_bar,
                observed_spread=h1_spread,
                macro_events=macro_events,
                capital_independent=True,
            )

        for strategy in STRATEGIES:
            label = f"{strategy}_h1h4"
            generator = backtest._SIGNAL_GENERATORS[strategy]
            candidates = generator(h1_mid, h4_filter_mid)
            runs[label] = backtest.evaluate_candidates_with_risk(
                candidates,
                h1_mid,
                strategy=label,
                cost_model=cost_model,
                broker_config=broker_config,
                risk_limits=RiskLimits(),
                regime_by_bar=regime_by_bar,
                observed_spread=h1_spread,
                macro_events=macro_events,
                capital_independent=True,
            )

        metrics_by_label = {
            label: backtest.compute_metrics(result.trades, rng_seed=RNG_SEED)
            for label, result in runs.items()
        }

        if write_trials:
            for label in runs:
                registry.record_trial(
                    session,
                    instrument=instrument,
                    strategy=label,
                    params={},
                    cost_params={"capital_independent": True},
                    data_source="real",
                    train_start=start,
                    train_end=start,
                    validation_start=start,
                    validation_end=validation_end,
                    test_start=test_start,
                    test_end=end,
                    rng_seed=RNG_SEED,
                    validation_metrics=_metrics_summary(metrics_by_label[label]),
                    test_metrics=None,
                )
            session.commit()

        n_trials = registry.count_trials(session, instrument=instrument, data_source="real")

    lines = [
        f"# Edge hypotheses -- {instrument}, H1-only, validation period only",
        "",
        f"- Validation period (held-out test period never loaded): {start} to {validation_end}",
        "- **M5/M15 are not available for this instrument**: its only history is natively H1 "
        "(Yahoo Finance's chart API, pulse.marketdata.yahoo_importer) -- there is no M1 to "
        "derive finer timeframes from. (a) London open, (b) New York open, and (d) macro drift "
        "are skipped outright: their entry windows are shorter than one H1 bar, so there is no "
        "honest way to compute them here.",
        "- Capital-independent: no minimum-size rejection, no capital-relative daily loss lock "
        "-- every other constraint (1 position, daily cap, no overnight, macro blackout, "
        "minimum hold) applies. Incomplete-bar rejection does not apply (no M1 to check against).",
        "- No parameter optimization: every threshold was fixed in code before this ran",
        f"- {n_trials} real trials now on record for {instrument} "
        f"({'written this run' if write_trials else 'dry run -- nothing written'})",
        "",
        f"**Caveat**: broker config/cost model used here is config/broker_example.yaml -- "
        f"XAUUSD terms, not real {instrument} specs. Net/cost figures below "
        "are illustrative only; gross R is unaffected (a pure price ratio).",
        "",
    ]
    for label, result in runs.items():
        lines += _hypothesis_report_section(label, result, metrics_by_label[label])

    text = "\n".join(lines) + "\n"
    if out_path:
        out_path.write_text(text)
    return text


MACRO_MEAN_REVERSION_LABEL = "hyp_macro_mean_reversion"


def run_macro_mean_reversion_once(out_path, write_trials: bool) -> str:
    """The pre-registered macro mean-reversion hypothesis
    (`pulse.strategy.hypotheses.generate_macro_mean_reversion_signals`),
    run exactly once, on exactly the two periods specified ahead of time --
    nothing else is looked at, and nothing about the hypothesis itself is
    touched after this runs, whatever the result:

    - XAUUSD's real 9-month test holdout (the period `run_backtest`
      reserves and never uses for anything) -- never used for this
      idea before, so using it once here is the one explicitly
      sanctioned exception, not a leak into the holdout that protects
      the original 3 strategies' own Porte A verdict.
    - NSXUSD's complete history, as a second, independent confirmation
      market (not a holdout test in its own right).

    `validation_metrics` is set equal to `test_metrics` for both: no
    separate validation-period run happens here (this runs exactly once per
    market), but the registry schema's `validation_metrics` field isn't
    nullable.
    """
    broker_config = load_broker_config()
    cost_model = CostModel.from_broker_config(broker_config)
    label = MACRO_MEAN_REVERSION_LABEL

    lines = [
        f"# {label} -- one-shot test",
        "",
        "- Pre-registered before this ran: entry 20 minutes after a real macro event (same "
        "delay as hyp_macro_drift, for the same reason -- clears the Risk Engine's own "
        "macro-blackout boundary), direction AGAINST that event's own move, ATR stop, default "
        "take_profit_r/max_bars (untouched project-wide defaults). Every parameter is copied "
        "verbatim from the already-committed hyp_macro_drift; only the direction sign changed.",
        "- Run exactly once, on exactly the two periods below. No other period was looked at, "
        "and nothing about this hypothesis is touched after this run lands in the registry, "
        "whatever the result.",
        "",
    ]

    with get_sessionmaker()() as session:
        # --- XAUUSD: the real 9-month test holdout ---
        instrument = "XAUUSD"
        start_ts = session.scalar(
            select(Candle.ts)
            .where(Candle.instrument == instrument, Candle.timeframe == "M1")
            .order_by(Candle.ts).limit(1)
        )
        end_ts = session.scalar(
            select(Candle.ts)
            .where(Candle.instrument == instrument, Candle.timeframe == "M1")
            .order_by(Candle.ts.desc()).limit(1)
        )
        start = max(date(2023, 1, 1), start_ts.date())
        end = end_ts.date()
        test_start = months_before(end, TEST_MONTHS)

        trigger_mid, trigger_spread = load_timeframe(session, instrument, TRIGGER_TF, start, end)
        filter_mid, _ = load_timeframe(session, instrument, FILTER_TF, start, end)
        counts = m1_bar_counts(session, instrument, TRIGGER_TF, start, end)
        incomplete = incomplete_mask(counts, TRIGGER_TF)
        regime_adx = backtest.adx_indicator(
            filter_mid["high"], filter_mid["low"], filter_mid["close"]
        )["adx"]
        regime_by_bar = signals.as_of_last_closed(regime_adx, trigger_mid.index)
        macro_events = macro_calendar.load_macro_events(session, start, end)

        candidates = hypotheses.generate_macro_mean_reversion_signals(
            trigger_mid, macro_events=macro_events
        )
        _, test_candidates = split_candidates(
            candidates, test_start=test_start, embargo_days=EMBARGO_DAYS
        )

        xau_result = backtest.evaluate_candidates_with_risk(
            test_candidates, trigger_mid,
            strategy=label, cost_model=cost_model, broker_config=broker_config,
            risk_limits=RiskLimits(), regime_by_bar=regime_by_bar,
            observed_spread=trigger_spread, incomplete_bars=incomplete,
            macro_events=macro_events, capital_independent=True,
        )
        xau_metrics = backtest.compute_metrics(xau_result.trades, rng_seed=RNG_SEED)

        if write_trials:
            registry.record_trial(
                session, instrument=instrument, strategy=label, params={},
                cost_params={"capital_independent": True}, data_source="real",
                train_start=start, train_end=start,
                validation_start=start, validation_end=test_start - timedelta(days=1),
                test_start=test_start, test_end=end,
                rng_seed=RNG_SEED,
                validation_metrics=_metrics_summary(xau_metrics),
                test_metrics=_metrics_summary(xau_metrics),
            )

        lines.append("## XAUUSD -- 9-month test holdout")
        lines.append("")
        lines += _hypothesis_report_section(label, xau_result, xau_metrics)[2:]

        # --- NSXUSD: complete history, confirmation market ---
        instrument = "NSXUSD"
        start_ts = session.scalar(
            select(Candle.ts)
            .where(Candle.instrument == instrument, Candle.timeframe == "M1")
            .order_by(Candle.ts).limit(1)
        )
        end_ts = session.scalar(
            select(Candle.ts)
            .where(Candle.instrument == instrument, Candle.timeframe == "M1")
            .order_by(Candle.ts.desc()).limit(1)
        )
        nsx_start = start_ts.date()
        nsx_end = end_ts.date()

        nsx_trigger_mid, nsx_trigger_spread = load_timeframe(
            session, instrument, TRIGGER_TF, nsx_start, nsx_end
        )
        nsx_filter_mid, _ = load_timeframe(session, instrument, FILTER_TF, nsx_start, nsx_end)
        nsx_counts = m1_bar_counts(session, instrument, TRIGGER_TF, nsx_start, nsx_end)
        nsx_incomplete = incomplete_mask(nsx_counts, TRIGGER_TF)
        nsx_regime_adx = backtest.adx_indicator(
            nsx_filter_mid["high"], nsx_filter_mid["low"], nsx_filter_mid["close"]
        )["adx"]
        nsx_regime_by_bar = signals.as_of_last_closed(nsx_regime_adx, nsx_trigger_mid.index)
        nsx_macro_events = macro_calendar.load_macro_events(session, nsx_start, nsx_end)

        nsx_candidates = hypotheses.generate_macro_mean_reversion_signals(
            nsx_trigger_mid, macro_events=nsx_macro_events
        )
        nsx_result = backtest.evaluate_candidates_with_risk(
            nsx_candidates, nsx_trigger_mid,
            strategy=label, cost_model=cost_model, broker_config=broker_config,
            risk_limits=RiskLimits(), regime_by_bar=nsx_regime_by_bar,
            observed_spread=nsx_trigger_spread, incomplete_bars=nsx_incomplete,
            macro_events=nsx_macro_events, capital_independent=True,
        )
        nsx_metrics = backtest.compute_metrics(nsx_result.trades, rng_seed=RNG_SEED)

        if write_trials:
            registry.record_trial(
                session, instrument=instrument, strategy=label, params={},
                cost_params={"capital_independent": True}, data_source="real",
                train_start=nsx_start, train_end=nsx_start,
                validation_start=nsx_start, validation_end=nsx_end,
                test_start=nsx_start, test_end=nsx_end,
                rng_seed=RNG_SEED,
                validation_metrics=_metrics_summary(nsx_metrics),
                test_metrics=_metrics_summary(nsx_metrics),
            )
            session.commit()

        lines.append("## NSXUSD -- complete history (confirmation market, not a holdout test)")
        lines.append("")
        lines += _hypothesis_report_section(label, nsx_result, nsx_metrics)[2:]

    lines += [
        "**Reminder**: this sample is far too small for Porte A, on either market -- Porte A "
        "needs >=300 out-of-sample trades, net expectancy > 0, and a 95% CI excluding zero "
        "after correction for the number of trials. This is a confirmatory look only, not a "
        "validated strategy, regardless of which way the numbers above point.",
        "",
    ]

    text = "\n".join(lines) + "\n"
    if out_path:
        out_path.write_text(text)
    return text


def main() -> None:
    parser = argparse.ArgumentParser(prog="pulse.strategy")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_run = subparsers.add_parser("run-backtest", help="Run the real backtest")
    p_run.add_argument("--instrument", default=INSTRUMENT_DEFAULT)
    p_run.add_argument("--out", type=Path, default=None)
    p_run.add_argument(
        "--no-write-trials",
        action="store_true",
        help="Don't record anything in the trial registry (dry run)",
    )

    p_risk_c5 = subparsers.add_parser(
        "run-risk-check-c5",
        help="The 3 strategies under the current risk framework, validation period only",
    )
    p_risk_c5.add_argument("--instrument", default=INSTRUMENT_DEFAULT)
    p_risk_c5.add_argument("--out", type=Path, default=None)
    p_risk_c5.add_argument(
        "--no-write-trials",
        action="store_true",
        help="Don't record anything in the trial registry (dry run)",
    )

    p_random = subparsers.add_parser(
        "run-random-baseline", help="Anti-bug control: random-entry baseline vs each strategy"
    )
    p_random.add_argument("--instrument", default=INSTRUMENT_DEFAULT)
    p_random.add_argument("--out", type=Path, default=None)

    p_hyp = subparsers.add_parser(
        "run-hypotheses", help="The 6 pre-registered edge hypotheses, validation period only"
    )
    p_hyp.add_argument("--instrument", default=INSTRUMENT_DEFAULT)
    p_hyp.add_argument("--out", type=Path, default=None)
    p_hyp.add_argument(
        "--no-write-trials",
        action="store_true",
        help="Don't record anything in the trial registry (dry run)",
    )

    p_hyp_h1 = subparsers.add_parser(
        "run-hypotheses-h1",
        help="The hypotheses for an H1-only instrument (no M1/M5/M15 -- see yahoo_importer)",
    )
    p_hyp_h1.add_argument("--instrument", default="WTIUSD")
    p_hyp_h1.add_argument("--out", type=Path, default=None)
    p_hyp_h1.add_argument(
        "--no-write-trials",
        action="store_true",
        help="Don't record anything in the trial registry (dry run)",
    )

    p_macro_mr = subparsers.add_parser(
        "run-macro-mean-reversion-once",
        help="The one-shot macro mean-reversion test (XAUUSD holdout + NSXUSD)",
    )
    p_macro_mr.add_argument("--out", type=Path, default=None)
    p_macro_mr.add_argument(
        "--no-write-trials",
        action="store_true",
        help="Don't record anything in the trial registry (dry run)",
    )

    args = parser.parse_args()
    if args.command == "run-backtest":
        text = run_backtest(args.instrument, args.out, write_trials=not args.no_write_trials)
        print(text)
    elif args.command == "run-risk-check-c5":
        text = run_risk_check_c5(args.instrument, args.out, write_trials=not args.no_write_trials)
        print(text)
    elif args.command == "run-random-baseline":
        text = run_random_baseline(args.instrument, args.out)
        print(text)
    elif args.command == "run-hypotheses":
        text = run_hypotheses(args.instrument, args.out, write_trials=not args.no_write_trials)
        print(text)
    elif args.command == "run-hypotheses-h1":
        text = run_hypotheses_h1_only(
            args.instrument, args.out, write_trials=not args.no_write_trials
        )
        print(text)
    elif args.command == "run-macro-mean-reversion-once":
        text = run_macro_mean_reversion_once(args.out, write_trials=not args.no_write_trials)
        print(text)


if __name__ == "__main__":
    main()
