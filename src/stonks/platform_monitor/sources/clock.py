"""Clock skew between this machine and the WSL VM.

``monitor-bridge`` runs in the VM and answers ``GET /health`` with its own
``now`` (epoch seconds). The skew is that time minus the middle of the
request, so the round trip does not count. With no bridge the part is off:
before the VM exists, everything shares one clock."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from stonks.platform_monitor.fetch import get_json
from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.sources.base import ResourceSource

__all__ = ["ClockSource"]


class ClockSource(ResourceSource):
    key = "clock"

    def __init__(
        self, settings: Any, get: Any = None, clock: Callable[[], float] = time.time
    ) -> None:
        super().__init__(settings)
        self.get = get or get_json
        self.clock = clock

    @classmethod
    def enabled(cls, settings: Any) -> bool:
        return settings.bridge_url is not None

    def every_seconds(self) -> float:
        return self.settings.clock_every_seconds

    def collect(self, now: float) -> SourceReading:
        url = str(self.settings.bridge_url).rstrip("/") + "/health"
        sent = self.clock()
        try:
            body = self.get(url, self.settings.source_timeout_seconds)
        except (OSError, ValueError) as exc:
            return SourceReading(
                source=self.key, measured_at=now, ok=False, error=type(exc).__name__
            )
        back = self.clock()
        remote = body.get("now") if isinstance(body, dict) else None
        if isinstance(remote, bool) or not isinstance(remote, int | float):
            return SourceReading(
                source=self.key, measured_at=now, ok=False, error="no time in answer"
            )
        skew = float(remote) - (sent + back) / 2.0
        return SourceReading(
            source=self.key,
            measured_at=now,
            metrics={"clock.skew_seconds": skew, "clock.round_trip_seconds": back - sent},
            detail={"skew_seconds": round(skew, 3), "round_trip_seconds": round(back - sent, 3)},
        )
