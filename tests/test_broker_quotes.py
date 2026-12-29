from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select

from pulse.db.models import BrokerQuote
from pulse.timeutil import utcnow


def test_insert_and_read_a_manual_quote(session):
    quote = BrokerQuote(
        instrument="XAUUSD",
        observed_at=datetime(2024, 1, 2, 9, 30, tzinfo=UTC),
        bid=Decimal("2062.100"),
        ask=Decimal("2062.450"),
        note="read by hand on the broker's screen",
        created_at=utcnow(),
    )
    session.add(quote)
    session.commit()

    stored = session.scalar(select(BrokerQuote).where(BrokerQuote.instrument == "XAUUSD"))
    assert stored.ask - stored.bid == Decimal("0.350")
