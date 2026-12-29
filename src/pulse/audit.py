"""Append-only audit trail. See `pulse.db.models.AuditLogEntry` for what
gets logged here and why.
"""

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pulse.db.models import AuditLogEntry, CostLedgerEntry
from pulse.timeutil import utcnow

# Auth events (pulse.api.auth_routes)
LOGIN_SUCCESS = "auth.login_success"
LOGIN_FAILED = "auth.login_failed"
LOGIN_LOCKED_OUT = "auth.login_locked_out"
LOGOUT = "auth.logout"

# Trading Journal events (pulse.api.journal_routes)
JOURNAL_TRADE_CREATED = "journal.trade_created"
JOURNAL_TRADE_CLOSED = "journal.trade_closed"


def log_event(session: Session, event_type: str, detail: dict | None = None) -> AuditLogEntry:
    row = AuditLogEntry(event_type=event_type, detail=detail or {}, created_at=utcnow())
    session.add(row)
    return row


def record_cost(
    session: Session, service: str, amount_ils: Decimal, note: str
) -> CostLedgerEntry:
    row = CostLedgerEntry(service=service, amount_ils=amount_ils, note=note, created_at=utcnow())
    session.add(row)
    return row


# Example budget for paid external services (none is used today).
MONTHLY_CAP_ILS = Decimal("50")
MONTHLY_TARGET_ILS = Decimal("20")


def monthly_spend_ils(session: Session, *, year: int, month: int) -> Decimal:
    start = datetime(year, month, 1, tzinfo=UTC)
    end = (
        datetime(year + 1, 1, 1, tzinfo=UTC)
        if month == 12
        else datetime(year, month + 1, 1, tzinfo=UTC)
    )
    total = session.scalar(
        select(func.coalesce(func.sum(CostLedgerEntry.amount_ils), Decimal("0"))).where(
            CostLedgerEntry.created_at >= start, CostLedgerEntry.created_at < end
        )
    )
    return total or Decimal("0")


def is_over_monthly_cap(session: Session, *, year: int, month: int) -> bool:
    return monthly_spend_ils(session, year=year, month=month) > MONTHLY_CAP_ILS
