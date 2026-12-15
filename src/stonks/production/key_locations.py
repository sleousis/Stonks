"""Where the owner keeps the keys a restore needs (REQ-OPS-ABS-4).

For the backup keys, ``STONKS_SECRET_KEYS`` and the bucket access the owner
records a place and who else can reach it, in words. A key value is refused
(:func:`holds_a_key`) and never repeated in an error, a log line or the
audit log. :func:`key_locations_check` puts a warning on the health report
until every place is recorded, and again when the last confirmation is older
than ``key_location_confirm_days``. Its detail names no place and no person,
because more people read the health report than this record.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, get_args

from stonks.config import HealthConfig
from stonks.logging import get_logger
from stonks.production.health import HealthCheck
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.key_locations")

KeyName = Literal["backup_keys", "secret_keys", "bucket_access"]
KEYS: tuple[KeyName, ...] = get_args(KeyName)

_WORDS: dict[KeyName, str] = {
    "backup_keys": "the backup keys",
    "secret_keys": "the app's secret keys",
    "bucket_access": "the bucket access",
}

#: The variables whose values must never be typed into a place.
_SECRET_ENV = (
    "STONKS_BACKUP_KEYS",
    "STONKS_SECRET_KEYS",
    "STONKS_OFFSITE_ACCESS_KEY_ID",
    "STONKS_OFFSITE_SECRET_ACCESS_KEY",
)
_ASSIGNMENT = re.compile(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\s*=\s*\S")
_TOKEN = re.compile(r"[A-Za-z0-9+/=_-]{24,}")
_SOLID = re.compile(r"[A-Za-z0-9+=_]{16,}")


class LooksLikeAKey(ValueError):
    """The text holds something that reads like a key. The message never
    repeats it. ``field`` is ``<key>.place`` or ``<key>.who_else``."""

    def __init__(self, field: str) -> None:
        super().__init__(
            "This looks like a key. Write only where it is kept, in words, for example"
            " the name of a password manager or a drawer."
        )
        self.field = field


@dataclass(frozen=True)
class KeyPlace:
    place: str
    who_else: str


@dataclass(frozen=True)
class KeyLocation:
    key: KeyName
    place: str
    who_else: str
    confirmed_by: str
    confirmed_at: datetime


def _configured_values() -> set[str]:
    values: set[str] = set()
    for name in _SECRET_ENV:
        for part in os.environ.get(name, "").split(","):
            part = part.strip()
            # A key ring entry is ``<id>:<key>``.
            values.update({part, part.partition(":")[2]})
    return {v for v in values if len(v) >= 6}


def holds_a_key(text: str) -> bool:
    """Whether ``text`` holds a configured secret or something shaped like a
    key. A short password in words cannot be told from a place."""
    if any(value in text for value in _configured_values()) or _ASSIGNMENT.search(text):
        return True
    for token in _TOKEN.findall(text):
        digits = sum(c.isdigit() for c in token)
        mixed = any(c.islower() for c in token) and any(c.isupper() for c in token)
        if digits >= 6 or (mixed and digits >= 2):
            return True
    return any(
        any(c.isdigit() for c in run) and any(c.isalpha() for c in run)
        for run in _SOLID.findall(text)
    )


def read(state: SqliteState) -> list[KeyLocation]:
    """What is recorded, in the order of :data:`KEYS`."""
    rows = {r["key"]: r for r in state.sql("SELECT * FROM key_locations")}
    return [
        KeyLocation(
            key=key,
            place=rows[key]["place"],
            who_else=rows[key]["who_else"],
            confirmed_by=rows[key]["confirmed_by"],
            confirmed_at=datetime.fromisoformat(rows[key]["confirmed_at"]),
        )
        for key in KEYS
        if key in rows
    ]


def confirm(
    state: SqliteState, places: Mapping[KeyName, KeyPlace], *, actor: str, now: datetime
) -> None:
    """Record every place as true at ``now``. All keys or none."""
    if set(places) != set(KEYS):
        raise ValueError("every key needs a place")
    clean: dict[KeyName, KeyPlace] = {}
    for key in KEYS:
        place, who = places[key].place.strip(), places[key].who_else.strip()
        if not place or not who:
            raise ValueError("every key needs a place and who else can reach it")
        for field, text in (("place", place), ("who_else", who)):
            if holds_a_key(text):
                raise LooksLikeAKey(f"{key}.{field}")
        clean[key] = KeyPlace(place, who)
    stamp = now.astimezone(UTC).isoformat()
    with state.transaction():
        for key, at in clean.items():
            state.execute(
                "INSERT INTO key_locations (key, place, who_else, confirmed_by, confirmed_at)"
                " VALUES (?, ?, ?, ?, ?) ON CONFLICT (key) DO UPDATE SET"
                " place = excluded.place, who_else = excluded.who_else,"
                " confirmed_by = excluded.confirmed_by, confirmed_at = excluded.confirmed_at",
                [key, at.place, at.who_else, actor, stamp],
            )
    _log.info("key_locations.confirmed", actor=actor)


def confirm_by(found: list[KeyLocation], config: HealthConfig) -> datetime | None:
    """When the next confirmation is due. ``None`` while a key has no place."""
    if len(found) < len(KEYS):
        return None
    oldest = min(x.confirmed_at for x in found)
    return oldest + timedelta(days=config.key_location_confirm_days)


def key_locations_check(state: SqliteState, config: HealthConfig, now: datetime) -> HealthCheck:
    """``key_locations``: always a warning, never a failure or a halt."""
    name = "key_locations"
    found = read(state)
    due = confirm_by(found, config)
    if due is None:
        known = {x.key for x in found}
        missing = ", ".join(_WORDS[k] for k in KEYS if k not in known)
        detail = f"nobody has recorded where these are kept: {missing}"
        return HealthCheck(name=name, ok=False, warning=True, detail=detail)
    last = min(x.confirmed_at for x in found)
    if now > due:
        return HealthCheck(
            name=name,
            ok=False,
            warning=True,
            detail=f"last confirmed {last:%Y-%m-%d}, so confirm again that it is still true",
        )
    return HealthCheck(
        name=name,
        ok=True,
        detail=f"confirmed {last:%Y-%m-%d}, next confirmation due {due:%Y-%m-%d}",
    )
