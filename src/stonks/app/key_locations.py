"""KeyLocationsService: where the keys are kept, for admins (REQ-OPS-ABS-4),
over :mod:`stonks.production.key_locations`.

Reading needs ``settings.read`` and confirming ``operations.run`` (both
admin). The audit row says who confirmed, never what was written.
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from stonks.accounts import AuditLog
from stonks.app.context import AppContext
from stonks.app.errors import FieldError, ValidationError
from stonks.app.serialize import UtcText
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.production.key_locations import (
    KEYS,
    KeyName,
    KeyPlace,
    LooksLikeAKey,
    confirm,
    confirm_by,
    read,
)
from stonks.store.state import SqliteState


class KeyLocationView(BaseModel):
    key: KeyName
    place: str | None = Field(default=None, description="Where it is kept, in words.")
    who_else: str | None = Field(default=None, description="Who else can reach it.")
    confirmed_at: UtcText | None = None


class KeyLocationsView(BaseModel):
    """Where the keys a restore needs are kept. Never a key value."""

    keys: list[KeyLocationView]
    due: bool = Field(description="A place is missing, or the confirmation is too old.")
    confirm_by: UtcText | None = Field(
        default=None,
        description="When the next confirmation is due. Null while a place is missing.",
    )


class KeyPlaceRequest(BaseModel):
    place: str = Field(
        min_length=1, max_length=200, description="Where it is kept, in words. Never the key."
    )
    who_else: str = Field(
        min_length=1, max_length=200, description='Who else can reach it, or "nobody".'
    )


class ConfirmKeyLocationsRequest(BaseModel):
    backup_keys: KeyPlaceRequest
    secret_keys: KeyPlaceRequest
    bucket_access: KeyPlaceRequest


class KeyLocationsService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def get(self, who: Principal) -> KeyLocationsView:
        require(who, Permission.SETTINGS_READ)
        with self._ctx.state() as state:
            return self._view(state)

    def confirm(
        self, who: Principal, request: ConfirmKeyLocationsRequest, *, ip: str | None = None
    ) -> KeyLocationsView:
        require(who, Permission.OPERATIONS_RUN)
        places: dict[KeyName, KeyPlace] = {}
        for key in KEYS:
            given: KeyPlaceRequest = getattr(request, key)
            places[key] = KeyPlace(given.place, given.who_else)
        with self._ctx.state() as state:
            with state.transaction():
                try:
                    confirm(state, places, actor=who.actor, now=datetime.now(UTC))
                except LooksLikeAKey as exc:
                    raise FieldError(exc.field, "looks_like_a_key", str(exc)) from exc
                except ValueError as exc:
                    raise ValidationError(str(exc)) from exc
                AuditLog(state).record(
                    who.actor, "key_locations.confirm", "key_locations", "all", ip=ip
                )
            return self._view(state)

    def _view(self, state: SqliteState) -> KeyLocationsView:
        found = read(state)
        by_key = {x.key: x for x in found}
        next_due = confirm_by(found, self._ctx.settings.production.health)
        return KeyLocationsView(
            keys=[
                KeyLocationView(
                    key=key,
                    place=x.place if (x := by_key.get(key)) else None,
                    who_else=x.who_else if x else None,
                    confirmed_at=x.confirmed_at.isoformat() if x else None,
                )
                for key in KEYS
            ],
            due=next_due is None or datetime.now(UTC) > next_due,
            confirm_by=next_due.isoformat() if next_due else None,
        )
