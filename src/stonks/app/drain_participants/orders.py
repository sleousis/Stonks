"""Manual orders (CD-51): no new order is sent while draining; one being
sent keeps the drain busy until the broker's answer is stored."""

from __future__ import annotations

from typing import Any, Literal

from stonks.app.drain_participants._base import BaseParticipant
from stonks.autodeploy.contract import DrainItem, DrainStatus
from stonks.core.progress import counted


class OrdersParticipant(BaseParticipant):
    name = "orders"

    def __init__(self, gate: Any) -> None:
        self.gate = gate

    def begin(self, drain: DrainStatus, *, long_jobs: Literal["wait", "checkpoint"]) -> None:
        self.gate.close()

    def items(self, drain: DrainStatus) -> list[DrainItem]:
        if not self.gate.sending:
            return []
        return [
            DrainItem(
                participant=self.name,
                kind="order",
                label=f"{counted(self.gate.sending, 'order')} being sent to a broker",
                state="busy",
            )
        ]

    def lift(self) -> None:
        self.gate.open()


def build(services: Any) -> OrdersParticipant | None:
    gate = getattr(services, "order_gate", None)
    return OrdersParticipant(gate) if gate is not None else None
