"""Sending a copy of a strategy to another member (REQ-FLOW-SHARE-2).

The sender gets a link to pass on. There is no list of members to pick from,
so nobody learns who else is here. The link opens for one signed-in person,
once, for :data:`LINK_DAYS` days. What travels is what a file holds: the
blocks and the hypothesis, the notes only when asked, a private list only as
its number of names (REQ-FLOW-SHARE-3).

The copy is frozen when it is sent, with how often the strategy was checked,
its practice end and whether its lockbox was opened. It starts a lineage of
its own with those numbers. Opening it makes a private draft and nothing
else: nothing runs and nothing is followed. The sender is told nothing about
it, neither who opened it nor whether anybody did.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

from stonks.accounts.audit import AuditLog
from stonks.app.draft_history import actor_of
from stonks.app.errors import NotFoundError, SaidError
from stonks.app.fair_tests import FairTests
from stonks.app.ownership import check_owner
from stonks.app.serialize import UtcDatetime
from stonks.app.studio_files import PrivateList
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.lab.lineage import Carried
from stonks.strategies.flow.words import Words

if TYPE_CHECKING:  # pragma: no cover
    from stonks.app.studio import StudioService

#: The console path a link opens.
COPY_PATH = "/studio/copy/"
LINK_DAYS = 7

_GONE = Words(
    "This link no longer works. It opens once, within {n} days. Ask for a new one.",
    "Αυτός ο σύνδεσμος δεν ισχύει πια. Ανοίγει μία φορά, μέσα σε {n} ημέρες. Ζητήστε νέον.",
).fill(n=LINK_DAYS)
_YOURS = Words(
    "This is your own strategy. The link is for somebody else.",
    "Αυτή είναι η δική σας στρατηγική. Ο σύνδεσμος είναι για κάποιον άλλο.",
)


class CopyRequest(BaseModel):
    notes: bool = Field(default=False, description="Send the notes along too.")


class SentCopy(BaseModel):
    path: str = Field(description="The page to pass on. It is shown once.")
    expires_at: UtcDatetime


class CopyPreview(BaseModel):
    """What the person who opens the link sees before taking the copy."""

    name: str
    hypothesis: str
    notes: str
    n_blocks: int
    n_checks: int = Field(description="How often it was checked before it was sent.")
    checks_unknown: bool
    lockbox_opened: bool
    missing_lists: list[PrivateList]
    expires_at: UtcDatetime


class TakenCopy(BaseModel):
    draft_id: str
    name: str
    missing_lists: list[PrivateList]


class StudioCopies:
    def __init__(self, studio: StudioService) -> None:
        self._studio = studio
        self._ctx = studio._ctx  # pyright: ignore[reportPrivateUsage]

    def send(self, draft_id: str, body: CopyRequest, principal: Principal) -> SentCopy:
        _, document = self._studio.flow.document(draft_id, principal)
        going = self._studio.files.outgoing(document, notes=body.notes)
        token = secrets.token_urlsafe(32)
        now = SYSTEM_CLOCK.now()
        ends = now + timedelta(days=LINK_DAYS)
        copy_id = f"copy_{uuid.uuid4().hex[:12]}"
        with self._ctx.state() as state, state.transaction():
            row = state.sql("SELECT owner_id FROM strategy_drafts WHERE id = ?", [draft_id])[0]
            if row["owner_id"] != principal.user_id:  # an admin sees drafts, and sends their own
                raise NotFoundError(f"no draft with id {draft_id!r}")
            past = FairTests(self._ctx.settings, state).carried(draft_id)
            state.execute(
                "INSERT INTO flow_copies (id, token_sha256, sender_id, draft_id, document_json,"
                " private_lists_json, n_checks, checks_unknown, practice_end, seen_until,"
                " lockbox_opened_at, created_at, expires_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    copy_id,
                    _hash(token),
                    principal.user_id,
                    draft_id,
                    json.dumps(going.document),
                    json.dumps([p.model_dump(mode="json") for p in going.private]),
                    past.checks,
                    int(past.unknown),
                    past.practice_end.isoformat() if past.practice_end else None,
                    past.seen_until.isoformat() if past.seen_until else None,
                    past.lockbox_opened_at,
                    now.isoformat(),
                    ends.isoformat(),
                ],
            )
            AuditLog(state).record(
                actor_of(principal.actor, principal.user_id),
                "studio.copy.sent",
                "strategy_draft",
                draft_id,
                details={"copy": copy_id, "with_notes": body.notes},
            )
        return SentCopy(path=f"{COPY_PATH}{token}", expires_at=ends)

    def stop(self, draft_id: str, principal: Principal) -> None:
        """Close every link of the draft that nobody used. The answer is the
        same when there was none, so it says nothing about who opened one."""
        with self._ctx.state() as state:
            rows = state.sql("SELECT owner_id FROM strategy_drafts WHERE id = ?", [draft_id])
            missing = f"no draft with id {draft_id!r}"
            if not rows:
                raise NotFoundError(missing)
            check_owner(rows[0]["owner_id"], principal, missing)
            state.execute(
                "DELETE FROM flow_copies WHERE draft_id = ? AND sender_id = ?",
                [draft_id, principal.user_id],
            )

    def preview(self, token: str, principal: Principal) -> CopyPreview:
        with self._ctx.state() as state:
            row = self._waiting(state, token, principal)
        document = json.loads(row["document_json"])
        return CopyPreview(
            name=str(document.get("name") or ""),
            hypothesis=str(document.get("hypothesis") or ""),
            notes=str(document.get("description") or ""),
            n_blocks=len(document.get("blocks") or []),
            n_checks=row["n_checks"],
            checks_unknown=bool(row["checks_unknown"]),
            lockbox_opened=row["lockbox_opened_at"] is not None,
            missing_lists=[
                PrivateList.model_validate(p) for p in json.loads(row["private_lists_json"])
            ],
            expires_at=datetime.fromisoformat(row["expires_at"]),
        )

    def take(self, token: str, principal: Principal) -> TakenCopy:
        """Make the copy a private draft of the person who opened the link."""
        from stonks.app.studio import DraftCreate

        with self._ctx.state() as state, state.transaction():
            row = self._waiting(state, token, principal)
            state.execute(
                "UPDATE flow_copies SET taken_at = ? WHERE id = ?",
                [SYSTEM_CLOCK.now().isoformat(), row["id"]],
            )
        try:
            document = json.loads(row["document_json"])
            missing = self._studio.files.forget_lists(
                document, json.loads(row["private_lists_json"]), principal.user_id
            )
            draft = self._studio.create_draft(
                DraftCreate(name=str(document.get("name") or "").strip()[:100], flow=document),
                owner_id=principal.user_id,
                actor=principal.actor,
                came_from="member",
                carried=Carried(
                    checks=row["n_checks"],
                    unknown=bool(row["checks_unknown"]),
                    practice_end=_day(row["practice_end"]),
                    seen_until=_day(row["seen_until"]),
                    lockbox_opened_at=row["lockbox_opened_at"],
                ),
            )
        except BaseException:
            with self._ctx.state() as state:
                state.execute("UPDATE flow_copies SET taken_at = NULL WHERE id = ?", [row["id"]])
            raise
        with self._ctx.state() as state:  # the copy lives in the draft now
            state.execute(
                "UPDATE flow_copies SET document_json = '{}', private_lists_json = '[]'"
                " WHERE id = ?",
                [row["id"]],
            )
        return TakenCopy(draft_id=draft.id, name=draft.name, missing_lists=missing)

    def _waiting(self, state: Any, token: str, principal: Principal) -> Any:
        rows = state.sql(
            "SELECT c.* FROM flow_copies c JOIN users u ON u.id = c.sender_id"
            " WHERE c.token_sha256 = ? AND c.taken_at IS NULL AND c.expires_at > ?"
            " AND u.status = 'active'",
            [_hash(token), SYSTEM_CLOCK.now().isoformat()],
        )
        if not rows:
            raise SaidError(_GONE.en, _GONE.el)
        if rows[0]["sender_id"] == principal.user_id:
            raise SaidError(_YOURS.en, _YOURS.el)
        return rows[0]


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None
