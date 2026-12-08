"""The auto deployer's ``state.json``: a deploy in progress shows as
"updating", so a planned restart is never reported as an outage."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.sources.base import ResourceSource

__all__ = ["UPDATING_PHASES", "DeploySource"]

#: Deployer phases in which the app may be stopped on purpose.
UPDATING_PHASES = frozenset({"draining", "backing_up", "swapping", "gate", "rolling_back"})


def _epoch(text: Any) -> float | None:
    if not isinstance(text, str):
        return None
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        return None
    return stamp.timestamp()


class DeploySource(ResourceSource):
    key = "deploy"

    @classmethod
    def enabled(cls, settings: Any) -> bool:
        return settings.deploy_state_path is not None

    def every_seconds(self) -> float:
        return self.settings.deploy_every_seconds

    def collect(self, now: float) -> SourceReading:
        path = self.settings.deploy_state_path
        if path is None:
            return SourceReading(source=self.key, measured_at=now, available=False)
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return SourceReading(source=self.key, measured_at=now, available=False)
        except (OSError, ValueError) as exc:
            return SourceReading(
                source=self.key, measured_at=now, ok=False, error=type(exc).__name__
            )
        if not isinstance(data, dict):
            return SourceReading(source=self.key, measured_at=now, ok=False, error="bad state file")
        phase = str(data.get("phase") or "idle")
        updated = _epoch(data.get("updated_at"))
        fresh = updated is not None and now - updated <= self.settings.deploy_state_fresh_seconds
        updating = fresh and phase in UPDATING_PHASES
        paused = data.get("paused") is not None
        return SourceReading(
            source=self.key,
            measured_at=now,
            metrics={"deploy.updating": 1.0 if updating else 0.0},
            detail={"phase": phase, "updating": updating, "fresh": fresh, "paused": paused},
        )
