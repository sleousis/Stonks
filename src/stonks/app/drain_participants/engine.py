"""The intraday engine: no restart is allowed while it runs (see
:mod:`stonks.app.drain_participants.blockers`). When the app went down in
the session all the same, a crash or a forced restart, the day goes on once
the app serves again."""

from __future__ import annotations

from typing import Any

from stonks.app.drain_participants._base import BaseParticipant


class EngineParticipant(BaseParticipant):
    name = "engine"

    def __init__(self, host: Any) -> None:
        self.host = host

    def resume(self) -> None:
        self.host.resume()


def build(services: Any) -> EngineParticipant:
    return EngineParticipant(services.engine_host)
