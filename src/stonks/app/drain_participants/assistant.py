"""Assistant answers streaming now (CD-53): a turn gets the grace period to
finish, then it stops at its next step with a ``paused`` event, and the app
goes on with it after the restart. A turn of the old, deprecated stream
ends at its next event instead."""

from __future__ import annotations

from typing import Any, Literal

from stonks.app.drain_participants._base import BaseParticipant
from stonks.autodeploy.contract import DrainItem, DrainStatus


class AssistantParticipant(BaseParticipant):
    name = "assistant"

    def __init__(self, streams: Any, grace: Any, chat: Any = None) -> None:
        self.streams = streams
        self._grace = grace
        self._chat = chat

    def begin(self, drain: DrainStatus, *, long_jobs: Literal["wait", "checkpoint"]) -> None:
        grace = float(self._grace())
        self.streams.begin_drain(grace)
        if self._chat is not None:
            self._chat.runtime.begin_drain(grace)

    def items(self, drain: DrainStatus) -> list[DrainItem]:
        self.streams.tick()
        busy = [conversation for conversation, _age in self.streams.live()]
        if self._chat is not None:
            busy.extend(self._chat.runtime.live())
        return [
            DrainItem(
                participant=self.name,
                kind="chat_turn",
                label=f"assistant answer in conversation {conversation[-6:]}",
                state="busy",
            )
            for conversation in busy
        ]

    def lift(self) -> None:
        self.streams.lift()
        if self._chat is not None:
            self._chat.runtime.lift_drain()
            self._chat.continue_after_update()

    def resume(self) -> None:
        """After a start: paused turns go on."""
        if self._chat is not None:
            self._chat.continue_after_update()


def build(services: Any) -> AssistantParticipant | None:
    streams = getattr(services, "chat_streams", None)
    if streams is None:
        return None
    return AssistantParticipant(
        streams,
        lambda: services.context.settings.deploy.chat_turn_grace_seconds,
        getattr(services, "assistant_chat", None),
    )
