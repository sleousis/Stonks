"""Time zones by IANA name, and the words for a time in one.

Stonks keeps every instant in UTC. A message a person reads shows it in
their zone with the zone named (REQ-ACCT-ID-9, REQ-QUAL-I18N-3). Which zone
is theirs: :mod:`stonks.accounts.timezones`.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

DEFAULT_ZONE = "UTC"


@cache
def _known() -> frozenset[str]:
    return frozenset(available_timezones()) | {DEFAULT_ZONE}


def known_zone(name: str | None) -> str | None:
    """``name`` when it is an IANA zone this server knows, else ``None``.
    Old names browsers still send (``Asia/Calcutta``) are known too."""
    return name if name in _known() else None


def in_zone(at: datetime, zone: str) -> datetime:
    """``at`` (naive means UTC) in ``zone``, or in UTC when it is unknown."""
    at = at.replace(tzinfo=UTC) if at.tzinfo is None else at
    try:
        return at.astimezone(ZoneInfo(zone))
    except (ZoneInfoNotFoundError, ValueError):
        return at.astimezone(UTC)


def zone_label(zone: str) -> str:
    """``America/New_York`` as ``New York time``, ``UTC`` as ``UTC``."""
    if "/" not in zone or zone.startswith("Etc/"):
        return zone.removeprefix("Etc/")
    return f"{zone.rsplit('/', 1)[1].replace('_', ' ')} time"


def clock_text(at: datetime, zone: str = DEFAULT_ZONE) -> str:
    """``14:30 Berlin time``: a clock time with its zone named."""
    local = in_zone(at, zone)
    return f"{local:%H:%M} {_label(local, zone)}"


def moment_text(at: datetime, zone: str = DEFAULT_ZONE) -> str:
    """``2026-12-14 14:30 Berlin time``."""
    local = in_zone(at, zone)
    return f"{local:%Y-%m-%d %H:%M} {_label(local, zone)}"


def _label(local: datetime, zone: str) -> str:
    # A name this server does not know was shown in UTC: say UTC.
    return zone_label(zone if getattr(local.tzinfo, "key", None) == zone else DEFAULT_ZONE)


def day_bounds(day: date, zone: str) -> tuple[datetime, datetime]:
    """The UTC start and end (exclusive) of the calendar day ``day`` in
    ``zone``, 23 or 25 hours apart when the clocks change."""
    try:
        tz = ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo(DEFAULT_ZONE)
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return start.astimezone(UTC), end.astimezone(UTC)
