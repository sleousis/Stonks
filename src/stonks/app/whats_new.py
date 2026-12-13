"""WhatsNewService: the What's new page and the dot that points to it.

The notes ship with the build (:mod:`stonks.whats_new`). What a person has
seen is kept on their account (``whats_new_seen``, migration 096), one row
per note, so a phone and a PC agree and a note that arrives late with an
older day still counts as unseen. Notes for admins are shown to admins only.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts.audit import iso_now
from stonks.accounts.models import Role
from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.store.state import SqliteState
from stonks.whats_new import Audience, LocalizedText, Note, NoteKind, shipped_notes

#: More ids than one page can hold is a mistake, not a person reading.
MAX_SEEN_IDS = 1000


class WhatsNewNoteView(BaseModel):
    id: str
    date: date
    kind: NoteKind
    #: Both languages, so the console switches without asking again.
    title: LocalizedText
    body: LocalizedText
    audience: Audience
    link: str | None
    version: str | None
    #: The person has opened the page since this note arrived.
    seen: bool


class WhatsNewView(BaseModel):
    #: Newest first.
    notes: list[WhatsNewNoteView]
    unseen: int


class WhatsNewUnseenView(BaseModel):
    unseen: int


class WhatsNewSeen(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The notes that were on screen. One that arrived since stays unseen.
    ids: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(max_length=MAX_SEEN_IDS)


class WhatsNewService:
    def __init__(
        self, context: AppContext, *, notes: Callable[[], Sequence[Note]] | None = None
    ) -> None:
        self._ctx = context
        self._notes = notes or shipped_notes

    def get(self, principal: Principal) -> WhatsNewView:
        require(principal, Permission.READ)
        notes = self._visible(principal)
        with self._ctx.state() as state:
            seen = self._seen(state, principal, notes)
        return WhatsNewView(
            notes=[
                WhatsNewNoteView(
                    id=n.id,
                    date=n.date,
                    kind=n.kind,
                    title=n.title,
                    body=n.body,
                    audience=n.audience,
                    link=n.link,
                    version=n.version,
                    seen=n.id in seen,
                )
                for n in notes
            ],
            unseen=sum(n.id not in seen for n in notes),
        )

    def unseen(self, principal: Principal) -> WhatsNewUnseenView:
        require(principal, Permission.READ)
        notes = self._visible(principal)
        with self._ctx.state() as state:
            seen = self._seen(state, principal, notes)
        return WhatsNewUnseenView(unseen=sum(n.id not in seen for n in notes))

    def mark_seen(self, principal: Principal, body: WhatsNewSeen) -> WhatsNewUnseenView:
        require(principal, Permission.READ)
        if principal.scope.is_service:
            raise ValidationError("only a person can mark notes as seen")
        # Only notes this person may read: an unknown id is ignored, so a
        # page from an older or newer build never fails here.
        known = {n.id for n in self._visible(principal)}
        now = iso_now()
        with self._ctx.state() as state, state.transaction():
            for note_id in sorted(known.intersection(body.ids)):
                state.execute(
                    "INSERT INTO whats_new_seen (user_id, note_id, seen_at) VALUES (?, ?, ?)"
                    " ON CONFLICT (user_id, note_id) DO NOTHING",
                    [principal.user_id, note_id, now],
                )
        return self.unseen(principal)

    def _visible(self, principal: Principal) -> list[Note]:
        admin = principal.role is Role.ADMIN
        return [n for n in self._notes() if admin or n.audience == "everyone"]

    @staticmethod
    def _seen(state: SqliteState, principal: Principal, notes: Sequence[Note]) -> set[str]:
        if principal.scope.is_service:
            return {n.id for n in notes}  # a service has no dot to clear
        rows = state.sql(
            "SELECT note_id FROM whats_new_seen WHERE user_id = ?", [principal.user_id]
        )
        return {r["note_id"] for r in rows}
