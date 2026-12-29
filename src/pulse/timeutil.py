"""Time helpers. PULSE stores and computes every timestamp in UTC."""

from datetime import UTC, datetime

from pulse.config import get_settings

_frozen_at: datetime | None = None


def utcnow() -> datetime:
    return _frozen_at or datetime.now(UTC)


def freeze_clock(at: datetime | None) -> None:
    """Pins `utcnow()` to `at` (`None` restores the real clock). Only the
    demo replay (`pulse.demo`) calls this, so that "today" means the
    replayed day; the live system never does, and outside demo mode the
    call is refused.
    """
    global _frozen_at
    if at is not None and get_settings().trading_mode != "demo":
        raise RuntimeError("the clock can only be frozen with PULSE_TRADING_MODE=demo")
    _frozen_at = at
