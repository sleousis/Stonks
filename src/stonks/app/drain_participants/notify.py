"""Notification delivery (CD-52): deliveries keep going while the app
drains (the drain's own notices too); the drain waits until no delivery is
being sent right now, so none is half sent at the exit. At the exit the
worker stops between sends, puts every delivery it claimed but did not send
back in the outbox and claims no more (``DeliveryWorker.release``), so the
next start sends each one once."""

from __future__ import annotations

from typing import Any

from stonks.app.drain_participants._base import BaseParticipant
from stonks.autodeploy.contract import DrainItem, DrainStatus
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.progress import counted


class NotifyParticipant(BaseParticipant):
    name = "notify"

    def __init__(self, state: Any) -> None:
        self._state = state

    def items(self, drain: DrainStatus) -> list[DrainItem]:
        now = SYSTEM_CLOCK.now().isoformat()
        with self._state() as state:
            if not state.sql(
                "SELECT 1 FROM sqlite_master WHERE type = 'table'"
                " AND name = 'notification_deliveries'"
            ):
                return []
            rows = state.sql(
                "SELECT COUNT(*) AS n FROM notification_deliveries"
                " WHERE status = 'sending' AND next_attempt_at > ?",
                [now],
            )
        sending = int(rows[0]["n"]) if rows else 0
        if not sending:
            return []
        return [
            DrainItem(
                participant=self.name,
                kind="notifications",
                label=f"{counted(sending, 'notification')} being sent",
                state="busy",
            )
        ]


def build(services: Any) -> NotifyParticipant:
    return NotifyParticipant(services.context.state)
