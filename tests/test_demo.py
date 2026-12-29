"""Demo mode: it must stay separate from the live system, explain signals
consistently with the strategies, and quote the reports exactly."""

import json
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from pulse.api.main import app as live_app
from pulse.config import get_settings
from pulse.db.models import Candle
from pulse.demo import config, replay
from pulse.demo.app import _market_close, build_overview
from pulse.demo.explain import explain_signal
from pulse.live import engine
from pulse.live.paper import open_pending_candidate
from pulse.ml.models import DEFAULT_K_NEIGHBORS
from pulse.strategy import indicators, signals
from pulse.timeutil import freeze_clock, utcnow

ROOT = Path(__file__).resolve().parents[1]
STRATEGIES = list(engine.CORE_STRATEGY_GENERATORS)


@pytest.fixture
def demo_mode(monkeypatch):
    settings = get_settings().model_copy(update={"trading_mode": "demo"})
    monkeypatch.setattr("pulse.timeutil.get_settings", lambda: settings)


def _walk(n: int, freq_minutes: int, seed: int, start: datetime) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 3000.0 + np.cumsum(rng.standard_t(3, size=n) * 1.5)
    open_ = np.concatenate([[close[0]], close[:-1]])
    wick = rng.uniform(0.1, 1.5, size=n)
    index = pd.DatetimeIndex([start + timedelta(minutes=freq_minutes * i) for i in range(n)])
    return pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) + wick,
            "low": np.minimum(open_, close) - wick,
            "close": close,
        },
        index=index,
    )


def _frames(n: int = 4000):
    start = datetime(2025, 4, 1, tzinfo=UTC)
    trigger = _walk(n, 5, 7, start)
    hourly = trigger.resample("60min").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}
    )
    return trigger, hourly


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_explanation_agrees_with_every_generated_signal(strategy):
    trigger, hourly = _frames()
    candidates = engine.CORE_STRATEGY_GENERATORS[strategy](trigger, hourly)
    assert candidates
    for candidate in candidates:
        conditions = explain_signal(strategy, candidate.direction, candidate.ts, trigger, hourly)
        assert all(c.met for c in conditions), (candidate.ts, conditions)


def test_breakout_explanation_names_the_breakout_that_fired():
    """Asks the strategy itself: a signal that disappears when the retest
    window shrinks from `n` to `n - 1` bars came from the breakout `n` bars
    earlier."""
    trigger, hourly = _frames()
    channel = indicators.donchian(trigger["high"], trigger["low"], 20)
    fired = {0: Counter()} | {
        n: Counter(
            (s.ts, s.direction)
            for s in signals.generate_breakout_retest_signals(trigger, hourly, retest_window=n)
        )
        for n in range(1, 6)
    }
    assert fired[5]
    for ts, direction in fired[5]:
        age = max(n for n in range(1, 6) if fired[n][ts, direction] > fired[n - 1][ts, direction])
        band = channel["upper" if direction == "long" else "lower"]
        level = band.iloc[trigger.index.get_loc(ts) - age]
        shown = explain_signal("breakout_retest", direction, ts, trigger, hourly)[1]
        assert shown.value == f"broken level {level:.2f}", ts


def test_replay_and_overview_end_to_end(session, monkeypatch, demo_mode):
    trigger, _ = _frames(1500)
    now = utcnow()
    session.add_all(
        Candle(
            instrument=config.INSTRUMENT,
            timeframe=timeframe,
            ts=ts.to_pydatetime(),
            open_bid=Decimal(str(round(row.open, 5))),
            high_bid=Decimal(str(round(row.high, 5))),
            low_bid=Decimal(str(round(row.low, 5))),
            close_bid=Decimal(str(round(row.close, 5))),
            volume=Decimal("0"),
            source="synthetic",
            source_version="test",
            ingested_at=now,
        )
        for timeframe, frame in (
            ("M5", trigger),
            (
                "H1",
                trigger.resample("60min").agg(
                    {"open": "first", "high": "max", "low": "min", "close": "last"}
                ),
            ),
        )
        for ts, row in frame.iterrows()
    )
    session.flush()
    end = trigger.index[-1].to_pydatetime() + timedelta(minutes=5)
    monkeypatch.setattr(config, "DATA_START", trigger.index[0].to_pydatetime())
    monkeypatch.setattr(config, "REPLAY_START", trigger.index[0].to_pydatetime())
    monkeypatch.setattr(config, "AS_OF", end)

    frames = replay.load_frames(session)
    replay.replay(session, *frames, start=config.REPLAY_START, end=end)
    assert abs(utcnow() - datetime.now(UTC)) < timedelta(seconds=5)  # clock released

    overview = build_overview(session, end)
    day = overview["day"]
    assert day["candidates"] == day["accepted"] + day["rejected"] > 0
    assert day["accepted"] <= config.RISK_LIMITS.max_new_positions_per_day
    slippage = float(config.COST_MODEL.slippage_usd)
    for signal in overview["signals"]:
        sign = 1 if signal["direction"] == "long" else -1
        assert sign * (signal["entry"] - signal["stop_loss"]) > 0
        assert sign * (signal["take_profit"] - signal["entry"]) > 0
        # The time shown is the entry: the bar opening then opens at that price.
        opening = trigger["open"].loc[signal["ts"]]
        assert signal["entry"] == pytest.approx(opening + sign * slippage, abs=0.01)
        if signal["exit_to"]:
            assert signal["exit_to"] - signal["exit_from"] == replay.BAR
            bar = trigger.loc[signal["exit_from"]]
            assert bar["low"] - 0.01 <= signal["exit_price"] <= bar["high"] + 0.01

    # A signal on the last bar has no entry price yet: neither accepted nor rejected.
    open_pending_candidate(
        session,
        signals.CandidateSignal(trigger.index[-1], "no_such", "long", 3000.0, 1.0, "test"),
        instrument=config.INSTRUMENT,
        entry_zone_low=Decimal("2999"),
        entry_zone_high=Decimal("3001"),
    )
    assert build_overview(session, end)["day"] == day


def test_replayed_day_starts_flat_and_closes_before_the_market():
    assert config.REPLAY_START == datetime(2025, 5, 7, tzinfo=UTC)
    assert config.REPLAY_START.date() == config.AS_OF.date()
    # Gold's daily close, 17:00 in New York, is 21:00 UTC on that day.
    assert _market_close(config.AS_OF) == datetime(2025, 5, 7, 21, 0, tzinfo=UTC)
    cutoff = config.RISK_LIMITS.no_overnight_cutoff_local_time
    assert config.INSTRUMENT_CONFIG.tz_name == "UTC"
    assert cutoff < _market_close(config.AS_OF).time()


def test_clock_cannot_be_frozen_outside_demo_mode():
    assert get_settings().trading_mode != "demo"
    with pytest.raises(RuntimeError):
        freeze_clock(datetime(2025, 5, 7, tzinfo=UTC))
    assert abs(utcnow() - datetime.now(UTC)) < timedelta(seconds=5)


def test_nothing_outside_the_demo_uses_it_or_the_frozen_clock():
    package = ROOT / "src" / "pulse"
    users = [
        str(path.relative_to(package))
        for path in package.rglob("*.py")
        if path.parent.name != "demo"
        and re.search(
            r"(from|import) pulse\.demo|import.*freeze_clock|\.freeze_clock", path.read_text()
        )
    ]
    assert users == []


def test_frozen_clock_can_be_released(demo_mode):
    at = datetime(2025, 5, 7, tzinfo=UTC)
    freeze_clock(at)
    try:
        assert utcnow() == at
    finally:
        freeze_clock(None)
    assert utcnow() != at


def test_demo_routes_are_not_part_of_the_live_api():
    assert not [path for path in live_app.openapi()["paths"] if path.startswith("/demo")]


def test_replay_refuses_a_non_demo_database(monkeypatch):
    settings = get_settings().model_copy(
        update={"trading_mode": "paper", "database_url": "postgresql://u:p@h/pulse"}
    )
    monkeypatch.setattr(replay, "get_settings", lambda: settings)
    with pytest.raises(SystemExit):
        replay.require_demo_environment()


def test_demo_uses_the_fictitious_broker_config():
    assert config.BROKER_CONFIG_PATH.name == "broker_demo.yaml"
    assert config.BROKER_CONFIG_PATH.read_text().startswith("# FICTITIOUS")
    compose = (ROOT / "demo" / "docker-compose.yml").read_text()
    assert "../.env" not in compose and "env_file: .env" not in compose


def _doc_numbers(path: str) -> set[float]:
    text = (ROOT / path).read_text().replace("−", "-")
    text = re.sub(r"(?<=\d)[  ](?=\d{3}\b)", "", text)  # 18 790 -> 18790
    text = re.sub(r"(?<=\d),(?=\d{4}\b)", ".", text)  # -0,1454 -> -0.1454
    return {float(m) for m in re.findall(r"[-+]?\d+(?:\.\d+)?", text)}


def _numbers(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from _numbers(item)
    elif isinstance(value, list):
        for item in value:
            yield from _numbers(item)
    elif isinstance(value, int | float):
        yield float(value)


def test_every_report_number_shown_in_the_demo_is_in_its_report():
    reports = json.loads((ROOT / "frontend" / "src" / "demo" / "reports.json").read_text())
    # k is a code constant, not a report figure.
    assert reports["ml"]["knn"].pop("k") == DEFAULT_K_NEIGHBORS
    for name, section in reports.items():
        documented = _doc_numbers(section["source"])
        shown = set(_numbers({k: v for k, v in section.items() if k not in ("source", "period")}))
        assert not shown - documented, (name, shown - documented)
        text = (ROOT / section["source"]).read_text()
        for day in section["period"].split(" to "):
            assert day in text, (name, day)
