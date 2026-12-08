"""HTTP requests in progress (CD-45): the drain waits for them; one older
than a minute is named but does not hold the restart."""

from __future__ import annotations

from typing import Any

from stonks.app.drain_participants._base import BaseParticipant
from stonks.autodeploy.contract import DrainItem, DrainStatus

#: A request running longer than this is named, not waited for.
LONG_REQUEST_SECONDS = 60.0


class HttpParticipant(BaseParticipant):
    name = "http"

    def __init__(self, tracker: Any) -> None:
        self.tracker = tracker

    def items(self, drain: DrainStatus) -> list[DrainItem]:
        out = []
        for path, age in self.tracker.in_progress():
            out.append(
                DrainItem(
                    participant=self.name,
                    kind="request",
                    label=f"request {path}",
                    state="quiet" if age >= LONG_REQUEST_SECONDS else "busy",
                )
            )
        return out


def build(services: Any) -> HttpParticipant | None:
    tracker = getattr(services, "requests", None)
    return HttpParticipant(tracker) if tracker is not None else None
