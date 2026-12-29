from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from pulse.db.models import ServiceHeartbeat
from pulse.timeutil import utcnow


def beat(session: Session, service: str = "worker") -> None:
    now = utcnow()
    stmt = insert(ServiceHeartbeat).values(service=service, last_seen_at=now)
    stmt = stmt.on_conflict_do_update(
        index_elements=[ServiceHeartbeat.service], set_={"last_seen_at": now}
    )
    session.execute(stmt)
    session.commit()
