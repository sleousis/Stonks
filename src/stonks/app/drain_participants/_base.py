"""What every participant shares."""

from __future__ import annotations

from typing import Literal

from stonks.autodeploy.contract import Blocker, DrainItem, DrainStatus


class BaseParticipant:
    name = "base"

    def blockers(self) -> list[Blocker]:
        return []

    def begin(self, drain: DrainStatus, *, long_jobs: Literal["wait", "checkpoint"]) -> None:
        return None

    def items(self, drain: DrainStatus) -> list[DrainItem]:
        return []

    def lift(self) -> None:
        return None
