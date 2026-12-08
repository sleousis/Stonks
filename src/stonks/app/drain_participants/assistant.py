"""Assistant answers streaming now (CD-53): a turn gets the grace period to
finish, then its stream ends at the next event with a ``paused`` marker."""

from __future__ import annotations

from typing import Any, Literal

from stonks.app.drain_participants._base import BaseParticipant
from stonks.autodeploy.contract import DrainItem, DrainStatus


class AssistantParticipant(BaseParticipant):
    name = "assistant"

    def __init__(self, streams: Any, grace: Any) -> None:
        self.streams = streams
        self._grace = grace

    def begin(self, drain: DrainStatus, *, long_jobs: Literal["wait", "checkpoint"]) -> None:
        self.streams.begin_drain(float(self._grace()))

    def items(self, drain: DrainStatus) -> list[DrainItem]:
        self.streams.tick()
        return [
            DrainItem(
                participant=self.name,
                kind="chat_turn",
                label=f"assistant answer in conversation {conversation[-6:]}",
                state="busy",
            )
            for conversation, _age in self.streams.live()
        ]

    def lift(self) -> None:
        self.streams.lift()


def build(services: Any) -> AssistantParticipant | None:
    streams = getattr(services, "chat_streams", None)
    if streams is None:
        return None
    return AssistantParticipant(
        streams, lambda: services.context.settings.deploy.chat_turn_grace_seconds
    )
