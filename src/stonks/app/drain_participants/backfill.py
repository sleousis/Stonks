"""The hosted backfill (CD-47): it stops after the unit in flight with no
unit left in flight, its wish stays ``running``, and the next start (or a
lifted drain) carries on. No crash record is ever left by a restart."""

from __future__ import annotations

from typing import Any, Literal

from stonks.app.drain_participants._base import BaseParticipant
from stonks.autodeploy.contract import DrainItem, DrainStatus


class BackfillParticipant(BaseParticipant):
    name = "backfill"

    def __init__(self, backfill: Any, state: Any) -> None:
        self.backfill = backfill
        self._state = state
        self._was_running = False

    def begin(self, drain: DrainStatus, *, long_jobs: Literal["wait", "checkpoint"]) -> None:
        self._was_running = self.backfill.drain_stop()

    def _in_flight(self) -> list[str]:
        with self._state() as state:
            if not state.sql(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'backfill_units'"
            ):
                return []
            rows = state.sql(
                "SELECT phase, unit_key FROM backfill_units WHERE in_flight_at IS NOT NULL"
            )
        return [f"{r['phase']}:{r['unit_key']}" for r in rows]

    def items(self, drain: DrainStatus) -> list[DrainItem]:
        if not self._was_running:
            return []
        units = self._in_flight()
        if self.backfill.running_thread() or units:
            label = "backfill" + (f" (unit {', '.join(units)})" if units else "")
            return [
                DrainItem(
                    participant=self.name,
                    kind="backfill",
                    label=label + ", finishing its batch",
                    state="busy",
                    policy="checkpoint",
                )
            ]
        return [
            DrainItem(
                participant=self.name,
                kind="backfill",
                label="backfill",
                state="parked",
                policy="checkpoint",
            )
        ]

    def lift(self) -> None:
        if self._was_running:
            self._was_running = False
            self.backfill.drain_restart()


def build(services: Any) -> BackfillParticipant:
    return BackfillParticipant(services.backfill, services.context.state)
