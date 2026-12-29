from datetime import date

from pulse.strategy.registry import count_trials, record_trial

INSTRUMENT = "XAUUSD"


def _record(session, *, strategy="trend_pullback", data_source="synthetic"):
    return record_trial(
        session,
        instrument=INSTRUMENT,
        strategy=strategy,
        params={"ema_fast": 20},
        cost_params={"default_spread_usd": "0.74"},
        data_source=data_source,
        train_start=date(2020, 1, 1),
        train_end=date(2021, 1, 1),
        validation_start=date(2021, 1, 2),
        validation_end=date(2021, 6, 1),
        test_start=date(2021, 6, 2),
        test_end=date(2021, 12, 1),
        rng_seed=42,
        validation_metrics={"expectancy_r": 0.1},
    )


def test_record_trial_persists_and_is_retrievable(session):
    trial = _record(session)
    session.flush()

    assert trial.id is not None
    assert trial.strategy == "trend_pullback"
    assert trial.validation_metrics == {"expectancy_r": 0.1}
    assert trial.test_metrics is None


def test_record_trial_accepts_a_long_composed_strategy_label(session):
    # e.g. a hypothesis generator name + a granularity suffix, like
    # pulse.strategy.cli's H1-only report uses.
    label = "hyp_asian_range_mean_reversion_h1"
    assert len(label) > 32  # the original (too narrow) column width

    trial = _record(session, strategy=label)
    session.flush()

    assert trial.strategy == label


def test_count_trials_filters_correctly(session):
    _record(session, data_source="synthetic")
    _record(session, data_source="synthetic")
    _record(session, data_source="real", strategy="breakout_retest")

    assert count_trials(session, instrument=INSTRUMENT) == 3
    assert count_trials(session, instrument=INSTRUMENT, data_source="synthetic") == 2
    assert count_trials(session, instrument=INSTRUMENT, data_source="real") == 1
    assert count_trials(session, instrument=INSTRUMENT, strategy="breakout_retest") == 1
    assert count_trials(session, instrument="OTHER") == 0
