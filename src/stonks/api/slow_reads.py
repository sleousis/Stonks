"""Put a route that reads a slow source behind one bound (REQ-QUAL-RES-2).

A slow source is one that can stall: a cold or locked lake, a big state
read, a broker. :func:`bounded` waits ``[api] slow_read_wait_seconds`` (3)
for the fresh answer. After that the caller gets the last known one with
its age in seconds in :data:`AGE_HEADER`, or 503 ``still_reading`` with
``Retry-After`` when nothing is known yet. The read goes on alone, and
callers that arrive meanwhile join it (REQ-QUAL-RES-3).

:data:`SLOW_READ_ROUTES` names every route that must answer within the
bound. ``tests/faults/test_slow_reads.py`` stalls each one. A new route
over a slow source is added there.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable

from fastapi import Response

from stonks.app.services import Services
from stonks.auth import Principal

#: Set on an answer from the last known value only: its age in seconds.
AGE_HEADER = "X-Stonks-Age-Seconds"

#: ``operationId`` of every route behind :func:`bounded`.
SLOW_READ_ROUTES: tuple[str, ...] = (
    "getBrokerGateways",
    "getDataCoverage",
    "getHealthReport",
    "getLiveMargin",
    "getLiveRisk",
    "getPriceFreshness",
    "getStrategySummary",
    "getTcaSummary",
    "getTodayMarkets",
    "listCoverage",
    "listShadowPnl",
)


def person(principal: Principal) -> Hashable:
    """The part of a key that keeps one person's answer from another."""
    return (principal.user_id, principal.kind, principal.role)


def bounded[T](
    services: Services,
    response: Response,
    name: str,
    fn: Callable[[], T],
    *,
    key: Hashable = None,
    what: str,
) -> T:
    """``fn()`` within the bound, or its last known answer for ``key``.
    ``key`` must hold every input of the answer, the person included when
    it depends on who asks. ``what`` names the read for the busy message."""
    reading = services.slow_reads.read(name, key, fn, what=what)
    if reading.age_seconds is not None and (reading.refreshing or reading.error is not None):
        response.headers[AGE_HEADER] = str(round(reading.age_seconds))
    return reading.value  # type: ignore[return-value]  # a read that ended has a value
