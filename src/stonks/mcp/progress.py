"""Progress notifications for tools that wait (REQ-API-MCP-15).

A client that sent a progress token hears about each change of the job the
tool waits on, and a sign of life every :data:`HEARTBEAT_SECONDS` when
nothing changes. Without a token, or outside an MCP request (the in-app
assistant), reporting does nothing.

A client that cancels the call ends the wait at once: the SDK cancels the
tool's task, and the wait sits in ``anyio.sleep`` or an HTTP read. The job
itself goes on, and ``cancel_job`` stops it.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver import Context

HEARTBEAT_SECONDS = 10.0
TOTAL = 100.0
#: The protocol wants every value above the last one, so a change without
#: a new percent moves by this much.
_STEP = 0.001


class JobProgress:
    """Reports one job's progress, in percent, to the calling client."""

    def __init__(
        self, ctx: Context[Any, Any] | None, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._ctx = ctx if ctx is not None and _in_request(ctx) else None
        self._clock = clock
        self._seen: tuple[Any, Any, Any] | None = None
        self._sent = 0.0
        self._at = 0.0

    async def update(self, job: dict[str, Any]) -> None:
        if self._ctx is None:
            return
        share, status = job.get("progress"), job.get("status")
        message = str(job.get("message") or status or "")
        seen = (share, message, status)
        now = self._clock()
        if seen == self._seen and now - self._at < HEARTBEAT_SECONDS:
            return
        percent = float(share) * TOTAL if isinstance(share, (int, float)) else 0.0
        value = max(min(percent, TOTAL), self._sent + _STEP)
        if value > TOTAL:
            return
        self._seen, self._sent, self._at = seen, value, now
        await self._ctx.report_progress(round(value, 3), TOTAL, message or None)


def _in_request(ctx: Context[Any, Any]) -> bool:
    try:
        return ctx.request_context is not None
    except ValueError:  # the SDK: "Context is not available outside of a request"
        return False
