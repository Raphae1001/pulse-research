"""ORM models. Import every model here so Alembic autogenerate sees it."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from pulse.db.base import Base


class ServiceHeartbeat(Base):
    """Last time each background service reported itself alive (UTC)."""

    __tablename__ = "service_heartbeats"

    service: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Candle(Base):
    """One OHLC bar, bid and (when observed) ask, at a given timeframe.

    `M1` rows are immutable: re-importing never overwrites a row, it only
    fills gaps (see `pulse.marketdata.importer` for Dukascopy,
    `pulse.marketdata.csv_importer` for histdata.com CSV). Higher
    timeframes are derived from `M1` and may be recomputed in place.

    The ask columns and `spread` are nullable: histdata.com's free CSV
    export is bid-only (see `csv_importer.py`), so a CSV-sourced row has
    no ask and a genuinely unobserved -- not zero -- spread. Code reading
    `spread` must treat `None` as "not observed", never as "zero spread"
    (`pulse.strategy.costs.effective_spread` already does this). Where
    both sides exist (Dukascopy), `spread` is `close_ask - close_bid`,
    computed the same way at every timeframe from that bar's own close,
    so it stays comparable across timeframes.
    """

    __tablename__ = "candles"

    instrument: Mapped[str] = mapped_column(String(16), primary_key=True)
    timeframe: Mapped[str] = mapped_column(String(3), primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)

    open_bid: Mapped[Decimal] = mapped_column(Numeric(12, 5), nullable=False)
    high_bid: Mapped[Decimal] = mapped_column(Numeric(12, 5), nullable=False)
    low_bid: Mapped[Decimal] = mapped_column(Numeric(12, 5), nullable=False)
    close_bid: Mapped[Decimal] = mapped_column(Numeric(12, 5), nullable=False)

    open_ask: Mapped[Decimal | None] = mapped_column(Numeric(12, 5), nullable=True)
    high_ask: Mapped[Decimal | None] = mapped_column(Numeric(12, 5), nullable=True)
    low_ask: Mapped[Decimal | None] = mapped_column(Numeric(12, 5), nullable=True)
    close_ask: Mapped[Decimal | None] = mapped_column(Numeric(12, 5), nullable=True)

    volume: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    spread: Mapped[Decimal | None] = mapped_column(Numeric(12, 5), nullable=True)

    source: Mapped[str] = mapped_column(String(32), nullable=False)
    source_version: Mapped[str] = mapped_column(String(32), nullable=False)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CandleImport(Base):
    """Per-(instrument, UTC day) ledger of M1 download/import attempts.

    This is what makes the downloader resumable and idempotent: before
    fetching a day, the importer checks here first, and a day is only ever
    re-fetched if it is missing or previously failed.
    """

    __tablename__ = "candle_imports"

    instrument: Mapped[str] = mapped_column(String(16), primary_key=True)
    trading_day: Mapped[date] = mapped_column(Date, primary_key=True)

    status: Mapped[str] = mapped_column(String(16), nullable=False)
    bar_count: Mapped[int] = mapped_column(Integer, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    source_version: Mapped[str] = mapped_column(String(32), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class BrokerQuote(Base):
    """A manually-entered broker price reading (real spread/slippage reference)."""

    __tablename__ = "broker_quotes"
    __table_args__ = (
        Index("ix_broker_quotes_instrument_observed_at", "instrument", "observed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument: Mapped[str] = mapped_column(String(16), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    bid: Mapped[Decimal] = mapped_column(Numeric(12, 5), nullable=False)
    ask: Mapped[Decimal] = mapped_column(Numeric(12, 5), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Trial(Base):
    """One backtested configuration and its result: the trial registry.
    Every run is recorded here, not just the ones that looked good, so a
    later report can correct for how many configurations were tried
    rather than judging the best one in isolation. Selection happens on
    `validation_metrics`; `test_metrics` is filled in only for a
    configuration actually taken to the held-out test period, which must
    never have been looked at during selection.
    """

    __tablename__ = "trials"
    __table_args__ = (
        Index("ix_trials_instrument_strategy_data_source", "instrument", "strategy", "data_source"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument: Mapped[str] = mapped_column(String(16), nullable=False)
    # Headroom beyond any current label (e.g. "hyp_asian_range_mean_
    # reversion_h1" is 34 chars): composed generator names + a
    # granularity suffix can get long, and a value too long for a
    # fixed-width column is a hard failure, not a truncation.
    strategy: Mapped[str] = mapped_column(String(64), nullable=False)
    params: Mapped[dict] = mapped_column(JSON, nullable=False)
    cost_params: Mapped[dict] = mapped_column(JSON, nullable=False)

    # "synthetic" (engine validation only, no conclusion is ever drawn from
    # it) or "real" -- kept apart so a trial count used to correct a real
    # finding never includes dev-time synthetic-data runs.
    data_source: Mapped[str] = mapped_column(String(16), nullable=False)

    train_start: Mapped[date] = mapped_column(Date, nullable=False)
    train_end: Mapped[date] = mapped_column(Date, nullable=False)
    validation_start: Mapped[date] = mapped_column(Date, nullable=False)
    validation_end: Mapped[date] = mapped_column(Date, nullable=False)
    test_start: Mapped[date] = mapped_column(Date, nullable=False)
    test_end: Mapped[date] = mapped_column(Date, nullable=False)

    rng_seed: Mapped[int] = mapped_column(Integer, nullable=False)
    source_version: Mapped[str] = mapped_column(String(32), nullable=False)

    validation_metrics: Mapped[dict] = mapped_column(JSON, nullable=False)
    test_metrics: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MLModel(Base):
    """The model registry: one row per fitted model VERSION, distinct from
    `Trial` above (one backtested CONFIGURATION's result). Created always
    as `status="shadow"` -- `pulse.ml.registry.promote_model` is the only
    way to move a row to "promoted", and only once every promotion
    criterion is met; nothing here ever flips that on its own.
    `rollback_of_id` points at the model a promotion replaced, so a
    rollback has something concrete to restore.
    """

    __tablename__ = "ml_models"
    __table_args__ = (
        Index("ix_ml_models_instrument_model_family", "instrument", "model_family"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument: Mapped[str] = mapped_column(String(16), nullable=False)
    model_family: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    feature_names: Mapped[list] = mapped_column(JSON, nullable=False)

    train_start: Mapped[date] = mapped_column(Date, nullable=False)
    train_end: Mapped[date] = mapped_column(Date, nullable=False)
    # The confidence threshold this model version is meant to alert at
    # (the per-threshold validation report is what chooses this).
    threshold: Mapped[Decimal] = mapped_column(Numeric(4, 2), nullable=False)

    validation_metrics: Mapped[dict] = mapped_column(JSON, nullable=False)
    test_metrics: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    shadow_metrics: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # "shadow" (scoring live paper candidates, never gating them) ->
    # "promoted" (the one model/threshold actually used to accept/reject
    # a signal) -> "retired" (superseded or rolled back).
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    shadow_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    promoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rollback_of_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    artifact_path: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class NewsItem(Base):
    """A news headline relevant to gold/Fed/dollar/inflation/geopolitics,
    from GDELT or an RSS feed. Title, link, source and timestamps only --
    never the article body. Purely a background collector: it has no
    influence on signals until a positive out-of-sample ablation says
    otherwise.
    """

    __tablename__ = "news_items"
    __table_args__ = (
        UniqueConstraint("url", name="uq_news_items_url"),
        Index("ix_news_items_published_at", "published_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    topics: Mapped[str] = mapped_column(String(128), nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MacroEvent(Base):
    """One major US macro announcement (NFP, CPI, PCE, GDP, FOMC
    decision), timestamped in UTC at its real, as-released time -- not
    a date alone. Feeds the Risk Engine's macro blackout window
    (`pulse.risk.rules.is_within_macro_blackout`) so it can actually be
    enforced on historical dates, which it could not be until this
    table had real coverage.

    `event_type`/`source` are deliberately free-text, not an enum: new
    event types (FOMC minutes, a different country) or sources can be
    added without a migration.
    """

    __tablename__ = "macro_events"
    __table_args__ = (
        UniqueConstraint("event_type", "occurred_at", name="uq_macro_events_type_occurred_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    source_version: Mapped[str] = mapped_column(String(32), nullable=False)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PolymarketSnapshot(Base):
    """An hourly price snapshot of a Polymarket market relevant to
    gold/Fed/dollar/inflation/geopolitics (Gamma API, free). Same role
    as `NewsItem`: background collection only, no influence on signals.
    """

    __tablename__ = "polymarket_snapshots"
    __table_args__ = (
        UniqueConstraint("market_id", "snapshot_at", name="uq_polymarket_market_snapshot"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # Polymarket's real conditionId is "0x" + 64 hex chars = 66 -- 96
    # leaves headroom rather than matching that exactly.
    market_id: Mapped[str] = mapped_column(String(96), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    topics: Mapped[str] = mapped_column(String(128), nullable=False)
    outcome_prices: Mapped[dict] = mapped_column(JSON, nullable=False)
    volume: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    snapshot_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SignalState:
    """Signal states: CANDIDATE, BUY, SELL, WAIT, REJECT, EXPIRED, each
    with its reason. `WAIT` is deliberately not a value
    `TradeRecord.signal_state` ever takes: it describes the *feed* being
    too stale to evaluate anything this cycle
    (`pulse.live.engine.LiveCycleResult.feed_state`), a state with no
    candidate and therefore no row to attach it to -- a `TradeRecord` only
    ever exists once a real candidate was generated.

    `CANDIDATE`: a fresh signal sits `status="pending"`/
    `signal_state=CANDIDATE` for the short window (usually one live poll
    cycle) until the next bar's execution price exists, then is always
    confirmed into `BUY`/`SELL`/`REJECT` by the Risk Engine -- PAPER
    tracking never leaves a candidate un-resolved, so every one still gets
    a real outcome to learn from. `EXPIRED` stays defined but is never
    written by the paper engine: the alert's own 2-minute validity / "price
    left the zone" lapse is a LIVE DISPLAY concept only (computed from
    `created_at` and the current price at read time, in the API layer),
    never a stored terminal state.
    """

    CANDIDATE = "CANDIDATE"
    BUY = "BUY"
    SELL = "SELL"
    REJECT = "REJECT"
    EXPIRED = "EXPIRED"

    ALL = (CANDIDATE, BUY, SELL, REJECT, EXPIRED)
    TAKEN = (BUY, SELL)  # accepted by the Risk Engine, direction-specific


class TradeRecord(Base):
    """The single `trades` table, `mode` in {backtest, paper, manual}:
    every signal candidate generated live is tracked to its
    real outcome (TP/SL/time), whether or not it passed the Risk
    Engine or was ever taken -- `signal_state`/`rejection_reason`
    record that decision separately from the outcome itself, so "what
    actually happened" and "would this have been allowed" are both
    visible. `mode="manual"` rows are the Trading Journal: fills made by
    hand at a broker (`real_entry_price`/`real_exit_price`/`notes`),
    null for paper/backtest rows.

    Unlike the backtest's in-memory `Trade` dataclass (`pulse.strategy.
    backtest`), a paper trade's outcome isn't known at insert time --
    it starts `status="open"` and is closed incrementally as real bars
    arrive (`pulse.live.paper`), the same triple-barrier rule
    (`pulse.strategy.labeling.label_triple_barrier`) just applied one
    new bar at a time instead of all at once against known history.
    """

    __tablename__ = "trades"
    __table_args__ = (
        Index("ix_trades_instrument_mode_status", "instrument", "mode", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    instrument: Mapped[str] = mapped_column(String(16), nullable=False)
    strategy: Mapped[str] = mapped_column(String(64), nullable=False)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)

    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    entry_price: Mapped[Decimal] = mapped_column(Numeric(12, 5), nullable=False)
    stop_distance: Mapped[Decimal] = mapped_column(Numeric(12, 5), nullable=False)
    take_profit_r: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    # The alert's own entry zone (min/max price) at signal time (bid/ask
    # around the signal bar's mid price) -- null for rows written before
    # this column existed; a `status="pending"` CANDIDATE row that hasn't
    # been confirmed yet is given a provisional zone.
    entry_zone_low: Mapped[Decimal | None] = mapped_column(Numeric(12, 5), nullable=True)
    entry_zone_high: Mapped[Decimal | None] = mapped_column(Numeric(12, 5), nullable=True)
    # The ML confidence score shown in the alert. NULL until a shadow
    # model scores the row -- never fabricated as a placeholder number.
    ml_confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    # The shadow KNN model's own number of independent episodes (not just
    # the number of similar situations) -- null alongside ml_confidence
    # until a shadow model scores this row.
    ml_n_episodes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Precomputed once at entry (same rules evaluate_candidates_with_risk
    # uses): when TP/time become active, and the absolute forced-exit
    # deadline. SL is always live -- no "until" field needed for it.
    min_hold_until_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    max_hold_until_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    # One of SignalState.ALL -- BUY/SELL (taken), REJECT (reason in
    # rejection_reason) or CANDIDATE; see SignalState for EXPIRED.
    signal_state: Mapped[str] = mapped_column(String(16), nullable=False)
    rejection_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)

    # pending (a CANDIDATE alert awaiting next-bar execution
    # data, excluded from update_open_trades* and from has_open_
    # position by construction) | open | closed
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    outcome: Mapped[str | None] = mapped_column(String(8), nullable=True)  # tp | sl | time
    exit_ts: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    exit_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 5), nullable=True)
    r_multiple_gross: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)

    # Trading Journal only (mode="manual"); null for backtest/paper.
    real_entry_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 5), nullable=True)
    real_exit_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 5), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # The taken / not taken button on each alert -- the user's own record
    # of whether they actually took this signal at their broker.
    # Null = not yet answered; distinct from mode="manual" Journal rows,
    # which record the REAL entry/exit price once taken.
    taken: Mapped[bool | None] = mapped_column(nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class User(Base):
    """The PWA's single pre-provisioned login (password + TOTP).
    There is deliberately no signup endpoint -- this is a personal,
    loopback-only tool (`docker-compose.yml` publishes the API only on
    127.0.0.1), not a multi-tenant service, so the one user is created
    by hand via `pulse.auth.cli create-user`, never through the API.

    `password_hash` is Argon2id (`pulse.auth.security`); `totp_secret`
    is the raw base32 TOTP seed -- acceptable to store directly (not
    encrypted-at-rest) for a single-user local tool where the database
    itself is already private, same trust boundary as `.env`.
    """

    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("username", name="uq_users_username"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    totp_secret: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AuditLogEntry(Base):
    """Audit trail. Append-only (nothing in this codebase ever updates or
    deletes a row here): who/what/when for the security- and
    accountability-relevant actions a single-user local tool still needs a
    record of -- auth events (success, failure, lockout) and the user's own
    Trading Journal writes (a manual entry is a claim about what really
    happened at the broker, worth keeping an immutable trail of). Routine
    signal generation is NOT duplicated here: the `trades` table already is
    that record.
    """

    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_event_type_created_at", "event_type", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CostLedgerEntry(Base):
    """Spending on paid external services, with a hard monthly cap
    (`pulse.audit.MONTHLY_CAP_ILS`): one row per real or estimated
    charge, so `monthly_spend_ils` can answer "are we under the cap"
    without opening a billing console. Nothing is charged today.
    """

    __tablename__ = "cost_ledger"
    __table_args__ = (Index("ix_cost_ledger_service_created_at", "service", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    service: Mapped[str] = mapped_column(String(64), nullable=False)
    amount_ils: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
