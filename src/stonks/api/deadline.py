"""A time budget for every request (REQ-API-JOBS-9).

A request that has not started its answer within ``[api]
request_budget_seconds`` gets 503 ``timeout`` with ``Retry-After``, so a
slow route never holds the connection open. The route itself is not
stopped: a write cut half way would be worse than a late one. It finishes
in the background and its answer is dropped. A write's Idempotency-Key
still records that answer, so a retry with the same key gets it instead of
running twice. A late request stays in the drain's count until it ends,
so a restart waits for it (REQ-OPS-CD-45).

The budget covers the time to the first byte only. An event stream or a
download that has started is never cut. Long work belongs in a job.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
from collections.abc import Callable
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stonks.api.errors import PROBLEM_MEDIA_TYPE
from stonks.logging import get_logger

_log = get_logger("stonks.api.deadline")

#: Seconds a client should wait before asking again after a timeout.
RETRY_AFTER_SECONDS = 5

#: Requests past their budget that still run, held so they are not
#: garbage collected before they finish.
_late: set[asyncio.Future[None]] = set()


def _timeout_body(path: str, budget: float) -> bytes:
    return json.dumps(
        {
            "type": "about:blank",
            "title": "Service Unavailable",
            "status": 503,
            "detail": (
                f"the server did not finish within {budget:g} s. "
                "It may still finish, so reload before you try again"
            ),
            "instance": path,
            "code": "timeout",
        }
    ).encode()


class DeadlineMiddleware:
    """Pure ASGI. ``budget()`` is read on every request (console settings
    change it live). A budget of 0 turns the deadline off. ``tracker`` is
    the drain's request count (:class:`~stonks.app.drain_gates.RequestTracker`)."""

    def __init__(
        self, app: ASGIApp, budget: Callable[[], float], tracker: Any | None = None
    ) -> None:
        self.app = app
        self.budget = budget
        self.tracker = tracker

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        budget = self.budget() if scope["type"] == "http" else 0.0
        if budget <= 0:
            await self.app(scope, receive, send)
            return
        started = asyncio.Event()
        expired = False

        async def guarded_send(message: Message) -> None:
            if expired:
                return  # the client already has its 503
            if message["type"] == "http.response.start":
                started.set()
            await send(message)

        task = asyncio.ensure_future(self.app(scope, receive, guarded_send))
        waiter = asyncio.ensure_future(started.wait())
        try:
            done, _ = await asyncio.wait(
                {task, waiter}, timeout=budget, return_when=asyncio.FIRST_COMPLETED
            )
        except BaseException:
            task.cancel()
            waiter.cancel()
            raise
        if not done:
            expired = True
            waiter.cancel()
            path = str(scope.get("path") or "")
            rid = self.tracker.begin(path) if self.tracker is not None else None
            _late.add(task)
            task.add_done_callback(functools.partial(_finished_late, self.tracker, rid))
            _log.warning(
                "api.request_timeout",
                method=scope.get("method"),
                path=path,
                budget_seconds=budget,
            )
            await _send_timeout(send, path, budget)
            return
        waiter.cancel()
        await task


def _finished_late(tracker: Any | None, rid: int | None, task: asyncio.Future[None]) -> None:
    """Forget a request that ran past its budget, reading its outcome so
    asyncio does not log it twice (the app already logged any error)."""
    _late.discard(task)
    if tracker is not None:
        tracker.end(rid)
    with contextlib.suppress(BaseException):
        task.result()


async def _send_timeout(send: Send, path: str, budget: float) -> None:
    body = _timeout_body(path, budget)
    await send(
        {
            "type": "http.response.start",
            "status": 503,
            "headers": [
                (b"content-type", PROBLEM_MEDIA_TYPE.encode()),
                (b"content-length", str(len(body)).encode()),
                (b"retry-after", str(RETRY_AFTER_SECONDS).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
