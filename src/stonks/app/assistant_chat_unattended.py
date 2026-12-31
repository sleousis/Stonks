"""Chat turns with nobody there: a person's task and the briefings
(CHAT-TASK-3).

They are normal server turns: the same loop, checks, event stream, time
limits and Stop button. What differs:

- They run as the person with the ``read`` scope only, in a research-only
  chat of their own, so nothing can change and no order can be drafted.
- A question is refused inside the turn instead of waiting for an answer
  (:attr:`~stonks.assistant.turn.types.TurnInput.unattended`).
- They wait behind people's own messages for the model, and use the model
  that is loaded when they may.
- They send no "answer is ready" notice. Who started them tells the person.
"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import anyio

from stonks.accounts.users import User
from stonks.app.assistant_views import ChatError
from stonks.assistant.chat_store import ChatStore, ConversationRow, MessageRow
from stonks.assistant.runtime.runner import AssistantRuntime
from stonks.auth import ApiScope, Principal

if TYPE_CHECKING:
    from stonks.assistant.settings import AssistantConfig

#: How often a turn that waits for the person's other answer looks again.
_POLL_SECONDS = 0.5


@dataclass(frozen=True)
class UnattendedTurn:
    conversation_id: str
    turn_id: str


@dataclass(frozen=True)
class UnattendedEnd:
    conversation_id: str
    #: The turn's outcome: ``answered``, ``deadline``, ``refused``, ``stopped``, ...
    ending: str
    #: Its last answer with words in it, if any.
    message: MessageRow | None


class ChatUnattendedMixin:
    store: ChatStore
    runtime: AssistantRuntime
    _loop: asyncio.AbstractEventLoop | None

    if TYPE_CHECKING:
        _legacy: Any

        @property
        def config(self) -> AssistantConfig: ...
        def _configured(self) -> None: ...
        def _running_runtime(self) -> None: ...
        def _start_user_turn(
            self,
            principal: Principal,
            conv: ConversationRow,
            client_message_id: str,
            text: str,
            attachment_ids: list[str],
            refs: list[dict[str, Any]],
            parent_id: int | None,
            kind: str,
            **extra: Any,
        ) -> tuple[MessageRow, str]: ...

    def can_start_unattended(self, user_id: str) -> bool:
        """Whether nothing of the person's runs or waits for the model. Their
        own messages always go first."""
        return (
            self.runtime.started
            and not self.runtime.draining
            and self.store.running_turn(user_id) is None
            and self.store.next_queued_for(user_id) is None
            and not self.store.paused_for_update(user_id)
        )

    def start_unattended(
        self,
        user: User,
        title: str,
        prompt: str,
        *,
        notes: Sequence[str] = (),
        portfolio_id: str | None = None,
        use_loaded: bool = True,
    ) -> UnattendedTurn:
        """Start the turn in a new chat, on the event loop's thread. Raises a
        ``busy`` :class:`ChatError` while the person has another answer."""
        self._configured()
        self._running_runtime()
        if not self.can_start_unattended(user.id):
            raise ChatError("Another answer is still running.", code="busy", status=409)
        # reads only, whatever the person's role allows
        principal = Principal.create(
            user_id=user.id,
            kind=user.kind,
            role=user.role,
            scopes=[ApiScope.READ],
            mfa_fresh=False,
            via="assistant",
        )
        conv = self.store.create(user.id, title, research_only=True, portfolio_id=portfolio_id)
        self.store.update(conv.id, mode="research")
        base = self.config
        chosen = (
            self._legacy.scheduled_config(base, use_loaded=use_loaded) if self._legacy else base
        )
        model = chosen.default_spec.id if chosen.model_name != base.model_name else None
        _message, turn_id = self._start_user_turn(
            principal,
            self.store.get(user.id, conv.id),
            f"unattended-{secrets.token_hex(8)}",
            prompt,
            [],
            [],
            None,
            "message",
            unattended=True,
            notes=tuple(notes),
            **({"model": model} if model else {}),
        )
        return UnattendedTurn(conv.id, turn_id)

    def unattended_end(self, turn: UnattendedTurn) -> UnattendedEnd | None:
        """How the turn ended, from the stored rows (any thread). None while
        it runs or waits for an update to end."""
        turns = self.store.turns_of(turn.conversation_id)
        row = next((t for t in turns if t.id == turn.turn_id), None)
        if row is None:  # the chat was deleted meanwhile
            return UnattendedEnd(turn.conversation_id, "stopped", None)
        while row.outcome == "continued":
            half = next((t for t in turns if t.parent_turn_id == row.id), None)
            if half is None:  # the second half is about to start
                return None
            row = half
        if row.status == "running" or row.outcome == "paused_update":
            return None
        answers = [
            m
            for m in self.store.all_messages(turn.conversation_id)
            if m.turn_id == row.id and m.role == "assistant" and m.content.strip()
        ]
        return UnattendedEnd(
            turn.conversation_id, row.outcome or "refused", answers[-1] if answers else None
        )

    async def ask_unattended(
        self, user: User, title: str, prompt: str, **options: Any
    ) -> UnattendedEnd:
        """Run one turn to its end, from any thread's event loop: the turn
        itself always runs on the server's. Cancelled, it stops the turn. It
        waits for a chat that is still starting, so the caller sets a limit."""
        while True:
            loop = self._loop
            if loop is not None:
                break
            await anyio.sleep(_POLL_SECONDS)
        work = self._ask(user, title, prompt, **options)
        if loop is asyncio.get_running_loop():
            return await work
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(work, loop))

    async def _ask(self, user: User, title: str, prompt: str, **options: Any) -> UnattendedEnd:
        while not self.can_start_unattended(user.id):
            self._running_runtime()
            if self.runtime.draining:  # the restart waits for us: the start says busy
                break
            if self.runtime.draining:  # the restart waits for us: the start says busy
                break
            await anyio.sleep(_POLL_SECONDS)
        turn = self.start_unattended(user, title, prompt, **options)
        try:
            while (end := self.unattended_end(turn)) is None:
                if self.runtime.is_running(turn.turn_id):
                    await self.runtime.wait(turn.turn_id)
                elif self.store.settle_paused(turn.turn_id, status="stopped", outcome="stopped"):
                    # an update came first: whoever waits here is told now
                    return UnattendedEnd(turn.conversation_id, "stopped", None)
                else:
                    await anyio.sleep(_POLL_SECONDS)
        except BaseException:
            with anyio.CancelScope(shield=True):
                await self.runtime.stop(turn.turn_id)
            raise
        return end
