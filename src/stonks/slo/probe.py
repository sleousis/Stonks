"""Asks the API if it answers, once a minute of market hours.

The scheduler's watchdog thread runs :class:`ApiProbe` next to the deadline
checks, inside ``stonks serve`` or in a scheduler of its own. It is a real
request to ``/api/health/live``, so an API that hangs reads as down. When
nothing runs, nothing is recorded, and that stretch counts as down too.

Until the API has answered once, nothing is recorded: a scheduler on a
machine with no API is not an outage.
"""

from __future__ import annotations

import os
import urllib.request
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any

from stonks.logging import get_logger
from stonks.scheduling.calendar import CalendarRangeError, get_calendar
from stonks.scheduling.config import resolved_api_url
from stonks.slo.store import SloStore
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.config import Settings

__all__ = ["ApiProbe", "api_probe_from_settings", "api_url", "set_local_port"]

_log = get_logger("stonks.slo.probe")

#: The port ``stonks serve`` bound in this process.
_local_port: int | None = None


def set_local_port(port: int | None) -> None:
    global _local_port
    _local_port = port


def api_url(settings: Settings, environ: Mapping[str, str] | None = None) -> str:
    """``[slo] probe_url``, else the scheduler's API, else this machine's."""
    env = os.environ if environ is None else environ
    url = settings.slo.probe_url or resolved_api_url(settings.scheduler, env)
    return (url or f"http://127.0.0.1:{_local_port or settings.api.port}").rstrip("/")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _answers(url: str, timeout: float) -> bool:
    # No proxy: the API is on this machine or its private network.
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))
    with opener.open(url + "/api/health/live", timeout=timeout) as response:
        return response.status == 200


class ApiProbe:
    """A :class:`~stonks.scheduling.deadman.WatchdogCheck`."""

    def __init__(
        self,
        settings: Settings,
        url: str | None = None,
        *,
        fetch: Callable[[str, float], bool] = _answers,
    ) -> None:
        self._settings = settings
        self._url = url
        self._fetch = fetch

    def check(self, now: datetime) -> bool | None:
        """True or False as the API answered, None when not asked."""
        cfg = self._settings.slo
        if not cfg.enabled:
            return None
        try:
            if not get_calendar(cfg.calendar).is_open_at(now):
                return None
        except CalendarRangeError:
            return None
        try:
            ok = self._fetch(self._url or api_url(self._settings), cfg.probe_timeout_seconds)
        except (OSError, ValueError) as exc:  # URLError and timeouts are OSErrors
            _log.warning("slo.api_did_not_answer", error_type=type(exc).__name__)
            ok = False
        with SqliteState(self._settings.state.path) as state:
            store = SloStore(state)
            if ok or store.first() is not None:
                store.record(now, ok=ok)
        return ok


def api_probe_from_settings(settings: Settings) -> ApiProbe:
    return ApiProbe(settings)
