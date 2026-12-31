from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from agentpost.db.models import Channel, QuotaLedger, utc_now


def utc_day_key(at: datetime | None = None) -> str:
    """Return YYYY-MM-DD in UTC for quota ledger accounting."""
    dt = (at or utc_now()).astimezone(UTC)
    return dt.strftime("%Y-%m-%d")


def next_utc_midnight(at: datetime | None = None) -> datetime:
    """Return the next UTC midnight timestamp (quota reset boundary)."""
    dt = (at or utc_now()).astimezone(UTC)
    next_day = dt.date() + timedelta(days=1)
    return datetime(next_day.year, next_day.month, next_day.day, 0, 0, 0, tzinfo=UTC)


class QuotaTracker:
    """Tracks per-channel daily API unit consumption in SQLite."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def get_used(self, channel_id: str, day_utc: str | None = None) -> int:
        day = day_utc or utc_day_key()
        with self._session_factory() as db:
            row = db.scalar(
                select(QuotaLedger).where(
                    QuotaLedger.channel_id == channel_id,
                    QuotaLedger.day_utc == day,
                )
            )
            return row.units_used if row is not None else 0

    def record(self, channel_id: str, units: int, day_utc: str | None = None) -> int:
        if units < 0:
            raise ValueError("Quota units to record must be non-negative")
        day = day_utc or utc_day_key()
        with self._session_factory() as db:
            row = db.scalar(
                select(QuotaLedger).where(
                    QuotaLedger.channel_id == channel_id,
                    QuotaLedger.day_utc == day,
                )
            )
            if row is None:
                row = QuotaLedger(channel_id=channel_id, day_utc=day, units_used=units)
                db.add(row)
            else:
                row.units_used += units
            db.commit()
            return row.units_used

    def can_afford(self, channel: Channel, units: int, day_utc: str | None = None) -> bool:
        if channel.daily_quota_limit is None:
            return True
        used = self.get_used(channel.id, day_utc=day_utc)
        return (used + units) <= channel.daily_quota_limit

    def get_remaining(self, channel: Channel, day_utc: str | None = None) -> int | None:
        if channel.daily_quota_limit is None:
            return None
        used = self.get_used(channel.id, day_utc=day_utc)
        return max(0, channel.daily_quota_limit - used)
