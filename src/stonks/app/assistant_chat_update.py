"""Chat turns across an update or a restart (REQ-OPS-CD-53).

The drain gives a running turn a grace period; after it the turn stops
before its next model call and is kept (:mod:`stonks.assistant.runtime.runner`).
This module saves who asked and what the turn needs, and starts the second
half once the app is back: from the last stored message, so a tool call that
already ran is read from the chat and never run again. A message sent while
the app drains is kept the same way and answered after the restart.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from stonks.accounts import Role
from stonks.app.assistant_views import ChatError, TurnAccepted
from stonks.assistant.chat_store import ChatStore, ConversationRow, TurnRow
from stonks.assistant.runtime.runner import TurnPlan
from stonks.auth.principal import Principal
from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.assistant.chat_loop import TurnState

_log = get_logger("stonks.app.assistant_chat")


def saved_principal(principal: Principal) -> dict[str, Any]:
    """Who asked, as plain JSON. A fresh second factor is never saved."""
    return {
        "user_id": principal.user_id,
        "kind": principal.kind,
        "scopes": sorted(s.value for s in principal.scopes),
        "via": principal.via,
        "credential_id": principal.credential_id,
        "toolsets": sorted(principal.toolsets) if principal.toolsets is not None else None,
    }


def restored_principal(data: dict[str, Any], role: str) -> Principal:
    """The same credential's scopes, clamped to the role stored now."""
    return Principal.create(
        user_id=data["user_id"],
        kind=data["kind"],
        role=Role(role),
        scopes=data["scopes"],
        mfa_fresh=False,
        via=data["via"],
        credential_id=data.get("credential_id"),
        toolsets=data.get("toolsets"),
    )


class ChatUpdateMixin:
    store: ChatStore
    _loop: asyncio.AbstractEventLoop | None = None
    _continue_asked: bool = False

    if TYPE_CHECKING:

        def _configured(self) -> None: ...
        def _dispatch_safely(self, owner_id: str) -> None: ...
        def _begin(
            self,
            principal: Principal,
            conv: ConversationRow,
            kind: str,
            *,
            user_message_id: int | None,
            parent_id: int | None,
            parent_turn_id: str | None = None,
            **extra: Any,
        ) -> TurnAccepted: ...

    # ---- before the restart ---------------------------------------------------------

    def pause_data(self, plan: TurnPlan, state: TurnState) -> dict[str, Any]:
        """Saved with a paused turn (``assistant_turns.flags_json``)."""
        # The step it was about to start does not count as used.
        used = max(0, state.steps - 1)
        return {
            "principal": saved_principal(plan.extra["principal"]),
            "notes": list(plan.extra.get("notes", ())),
            "continue_text": plan.extra.get("continue_text"),
            "extra_steps": int(plan.extra.get("extra_steps", 0)) - used,
            "unattended": bool(plan.extra.get("unattended")),
            "carried": state.carry(),
        }

    # ---- after it -------------------------------------------------------------------

    @asynccontextmanager
    async def accept_continues(self) -> AsyncIterator[None]:
        """While the runtime serves, paused turns can go on."""
        self._loop = asyncio.get_running_loop()
        try:
            if self._continue_asked:
                self._continue_all()
            yield
        finally:
            self._loop = None

    def continue_after_update(self) -> None:
        """Go on with every paused turn (from any thread). Before the
        runtime serves, it happens as soon as it does."""
        self._continue_asked = True
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._continue_all)

    def _continue_all(self) -> None:
        self._continue_asked = False
        for owner in dict.fromkeys(t.owner_id for t in self.store.paused_for_update()):
            self._dispatch_safely(owner)  # one turn a person; the next when it ends

    def continue_paused(self, owner_id: str) -> bool:
        """Start the second half of the person's oldest paused turn. False
        when none could start."""
        for turn in self.store.paused_for_update(owner_id):
            try:
                if self._continue_turn(turn):
                    return True
            except ChatError as exc:  # off or not ready: it stays paused
                _log.warning("assistant.continue_refused", turn_id=turn.id, code=exc.code)
                return False
            except Exception as exc:
                _log.error("assistant.continue_failed", turn_id=turn.id, error=type(exc).__name__)
                self.store.settle_paused(turn.id, status="interrupted", outcome="interrupted")
        return False

    def stop_paused(self, owner_id: str) -> None:
        """End the person's paused turns: their account is disabled or their
        session revoked, so no second half may run."""
        for turn in self.store.paused_for_update(owner_id):
            self.store.settle_paused(turn.id, status="stopped", outcome="stopped")

    def _continue_turn(self, turn: TurnRow) -> bool:
        self._configured()
        saved: dict[str, Any] = turn.extra["flags"]["after_update"]
        conv = self.store.conversation(turn.conversation_id)
        role = self.store.user_role(turn.owner_id)
        if (
            conv is None
            or conv.deleted_at is not None
            or role is None
            or not self.store.user_active(turn.owner_id)
        ):
            self.store.settle_paused(turn.id, status="stopped", outcome="stopped")
            return False
        if not self.store.settle_paused(turn.id, status="paused", outcome="continued"):
            return False
        try:
            self._begin(
                restored_principal(saved["principal"], role),
                conv,
                "resume",
                user_message_id=turn.user_message_id,
                parent_id=saved["parent_id"],
                parent_turn_id=turn.id,
                notes=tuple(saved.get("notes") or ()),
                continue_text=saved.get("continue_text"),
                extra_steps=int(saved.get("extra_steps") or 0),
                carried=saved.get("carried"),
                unattended=bool(saved.get("unattended")),
            )
        except ChatError:  # another answer runs, or not ready: it waits
            self.store.pause_again(turn.id)
            raise
        return True
