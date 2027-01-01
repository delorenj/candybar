"""Clock-free schedule strategies shared by scheduling and presentation.

Finite wall times are deliberately stricter than cron: gaps and folds are
invalid, not Vixie-adjusted. Construction never consults a clock; callers
validate newly supplied dates with ``require_future`` at the write boundary.
Reading a persisted definition must not reject its historical dates.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .timezones import resolve_timezone

LOCAL_MINUTE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:00)?")
ONE_MINUTE = timedelta(minutes=1)


def resolve_dates(dates: list[str] | tuple[str, ...], timezone: str) -> tuple[datetime, ...]:
    """Resolve exact local minutes once, rejecting aliases, gaps and folds."""
    if not isinstance(dates, (list, tuple)) or not dates:
        raise ValueError("dates must be a nonempty list of local ISO minutes")
    zone = resolve_timezone(timezone)
    if timezone == "posixrules" or timezone.startswith(("posix/", "right/")):
        raise ValueError("timezone must be an IANA zone key")
    seen_local: set[datetime] = set()
    seen_utc: set[datetime] = set()
    for value in dates:
        if not isinstance(value, str) or not LOCAL_MINUTE.fullmatch(value):
            raise ValueError("dates entries must be local YYYY-MM-DDTHH:MM or YYYY-MM-DDTHH:MM:00")
        wall = datetime.fromisoformat(value)
        if wall in seen_local:
            raise ValueError(f"duplicate/equivalent local date: {value}")
        seen_local.add(wall)
        candidates = {
            wall.replace(tzinfo=zone, fold=fold).astimezone(UTC)
            for fold in (0, 1)
            if wall.replace(tzinfo=zone, fold=fold).astimezone(UTC).astimezone(zone).replace(
                tzinfo=None
            ) == wall
        }
        if not candidates:
            raise ValueError(f"nonexistent local time {value} in {timezone}; choose an existing minute")
        if len(candidates) != 1:
            raise ValueError(f"ambiguous local time {value} in {timezone}; choose an unambiguous minute")
        fire = candidates.pop()
        if fire.second or fire.microsecond:
            raise ValueError(f"{value} in {timezone} does not resolve to a UTC minute")
        if fire in seen_utc:
            raise ValueError(f"duplicate resolved UTC instant: {value}")
        seen_utc.add(fire)
    return tuple(sorted(seen_utc))


def require_future(fires: tuple[datetime, ...], now: datetime) -> None:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    if any(fire <= now for fire in fires):
        raise ValueError("every newly supplied date must be in the future; no partial registration")


@dataclass(frozen=True)
class ScheduleStrategy:
    """One enumeration interface, with no clock, IO, or synthetic cron."""

    schedule: str | None = None
    dates: tuple[str, ...] | None = None
    timezone: str = "UTC"

    def __post_init__(self) -> None:
        if (self.schedule is None) == (self.dates is None):
            raise ValueError("define exactly one of schedule and dates")
        resolve_timezone(self.timezone)
        if self.dates is not None:
            resolve_dates(self.dates, self.timezone)
        else:
            from .dispatcher.firetimes import require_five_fields

            require_five_fields(self.schedule)

    @classmethod
    def of(cls, value: Any) -> ScheduleStrategy:
        dates = getattr(value, "dates", None)
        return cls(
            schedule=value.schedule,
            dates=tuple(dates) if dates is not None else None,
            timezone=getattr(value, "timezone", "UTC"),
        )

    @property
    def finite(self) -> bool:
        return self.dates is not None

    @property
    def instants(self) -> tuple[datetime, ...]:
        return resolve_dates(self.dates, self.timezone) if self.dates is not None else ()

    def between(self, start: datetime, end: datetime) -> Iterator[datetime]:
        from .dispatcher.firetimes import fire_times, require_utc_minute

        require_utc_minute(start)
        require_utc_minute(end)
        if self.finite:
            return (fire for fire in self.instants if start <= fire < end)
        return fire_times(self.schedule, resolve_timezone(self.timezone), start, end)

    def next(self, at: datetime) -> datetime | None:
        from .dispatcher.firetimes import END_OF_TIME

        return next(self.between(at, END_OF_TIME), None)

    def previous(self, before: datetime) -> datetime | None:
        if self.finite:
            return next((fire for fire in reversed(self.instants) if fire < before), None)
        from .dispatcher.firetimes import last_fire_before

        return last_fire_before(self.schedule, resolve_timezone(self.timezone), before)

    def matches(self, minute: datetime) -> bool:
        return next(self.between(minute, minute + ONE_MINUTE), None) is not None

    def wire(self) -> dict[str, Any]:
        if self.finite:
            return {"dates": list(self.dates), "timezone": self.timezone}
        return {"schedule": self.schedule, "timezone": self.timezone}

    def display(self) -> str:
        return ", ".join(self.dates) if self.finite else self.schedule
