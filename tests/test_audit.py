from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select

from pulse.audit import (
    LOGIN_SUCCESS,
    is_over_monthly_cap,
    log_event,
    monthly_spend_ils,
    record_cost,
)
from pulse.db.models import AuditLogEntry, CostLedgerEntry
from pulse.timeutil import utcnow


def test_log_event_persists_type_and_detail(session):
    log_event(session, LOGIN_SUCCESS, {"username": "alice"})
    session.commit()

    row = session.scalar(select(AuditLogEntry))
    assert row.event_type == LOGIN_SUCCESS
    assert row.detail == {"username": "alice"}


def test_log_event_defaults_detail_to_empty_dict(session):
    log_event(session, "some.event")
    session.commit()

    row = session.scalar(select(AuditLogEntry))
    assert row.detail == {}


def test_record_cost_persists_a_ledger_entry(session):
    record_cost(session, "example_service", Decimal("0.5"), "test backup")
    session.commit()

    row = session.scalar(select(CostLedgerEntry))
    assert row.service == "example_service"
    assert row.amount_ils == Decimal("0.5000")
    assert row.note == "test backup"


def test_monthly_spend_ils_sums_only_the_given_month(session):
    record_cost(session, "example_service", Decimal("1.0"), "jan")
    session.flush()
    # Backdate one entry into a different month by editing created_at directly.
    jan_row = session.scalar(select(CostLedgerEntry))
    jan_row.created_at = datetime(2026, 1, 15, tzinfo=UTC)
    record_cost(session, "example_service", Decimal("2.0"), "nov")
    session.flush()
    nov_row = session.scalars(select(CostLedgerEntry).order_by(CostLedgerEntry.id.desc())).first()
    nov_row.created_at = datetime(2026, 11, 15, tzinfo=UTC)
    session.commit()

    assert monthly_spend_ils(session, year=2026, month=1) == Decimal("1.0")
    assert monthly_spend_ils(session, year=2026, month=11) == Decimal("2.0")
    assert monthly_spend_ils(session, year=2026, month=6) == Decimal("0")


def test_monthly_spend_ils_handles_december_year_rollover(session):
    record_cost(session, "example_service", Decimal("1.0"), "dec")
    session.flush()
    row = session.scalar(select(CostLedgerEntry))
    row.created_at = datetime(2026, 12, 20, tzinfo=UTC)
    session.commit()

    assert monthly_spend_ils(session, year=2026, month=12) == Decimal("1.0")


def test_is_over_monthly_cap_true_once_above_the_cap(session):
    record_cost(session, "example_service", Decimal("150"), "over cap")
    session.commit()
    now = utcnow()
    assert is_over_monthly_cap(session, year=now.year, month=now.month)


def test_is_over_monthly_cap_false_under_the_cap(session):
    record_cost(session, "example_service", Decimal("1"), "under cap")
    session.commit()
    now = utcnow()
    assert not is_over_monthly_cap(session, year=now.year, month=now.month)
