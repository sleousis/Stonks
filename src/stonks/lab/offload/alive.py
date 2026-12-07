"""The lab worker's alive file, for a container healthcheck.

The worker touches one small file each time its loop polls the queue and
each time a running job's heartbeat beats. ``python -m stonks.lab.offload
alive`` then reports the worker healthy while that file is fresh. It is a
file stat, so Docker can run it every 30 s for free, and it needs no state
DB and no settings.

The file lives in the container's own ``/tmp`` (``STONKS_LAB_ALIVE_FILE``),
so each worker replica has its own.
"""

from __future__ import annotations

import os
import time
from collections.abc import Mapping
from pathlib import Path

from stonks.logging import get_logger

ALIVE_FILE_ENV = "STONKS_LAB_ALIVE_FILE"

_log = get_logger("stonks.lab.offload.alive")


class AliveFile:
    """Touch ``path`` to say "the worker loop is alive"."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AliveFile | None:
        value = (os.environ if env is None else env).get(ALIVE_FILE_ENV, "").strip()
        return cls(value) if value else None

    def touch(self) -> None:
        """Never raises: a failed touch shows up as an unhealthy container,
        not as a crashed worker."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.touch()
        except OSError as exc:
            _log.warning("lab_worker.alive_touch_failed", path=str(self.path), error=str(exc))


def is_fresh(path: str | Path, *, max_age_seconds: float, now: float | None = None) -> bool:
    """Whether ``path`` exists and was touched within ``max_age_seconds``."""
    try:
        mtime = Path(path).stat().st_mtime
    except OSError:
        return False
    return ((time.time() if now is None else now) - mtime) <= max_age_seconds
