"""Small shared gates the drain closes (docs/design/auto-deploy.md 12.4).

- :class:`RequestTracker`: HTTP requests in progress (the ``http``
  participant waits for them, CD-45).
- :class:`OrderGate`: while the app prepares to restart, a new order is not
  sent (a late order is worse than none, P49). A new manual order is kept
  as a held draft its owner confirms again after the restart, with the
  price checked fresh then (:class:`OrderHeld`). Approving a draft or an
  order ticket is refused and it keeps waiting. An order already being
  sent keeps the drain busy until the broker's answer is stored (CD-51).
- :class:`ChatStreams`: assistant answers streaming now; after the grace
  period they stop at the next event boundary with a ``paused`` marker
  (CD-53).
"""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from stonks.app.errors import ConflictError

__all__ = [
    "APPROVAL_HELD_MESSAGE",
    "ORDER_HELD_MESSAGE",
    "ChatStreams",
    "OrderGate",
    "OrderHeld",
    "RequestTracker",
]

#: What an owner reads when an order arrives while the app drains.
ORDER_HELD_MESSAGE = (
    "Stonks is updating. Your order was not sent. Confirm it again after the update."
)
#: What an owner reads when an approval arrives while the app drains.
APPROVAL_HELD_MESSAGE = (
    "Stonks is updating. Nothing was approved or sent, and it still waits for you. "
    "Approve it again after the update."
)


class OrderHeld(ConflictError):
    """409 ``order_held``: the order was not sent. It waits as the draft
    ``held_draft_id`` (when one could be made) for its owner to confirm
    again after the update."""

    code = "order_held"

    def __init__(self, held_draft_id: str | None) -> None:
        message = ORDER_HELD_MESSAGE
        if held_draft_id is not None:
            message += " It waits for you in Approvals."
        super().__init__(message)
        self.held_draft_id = held_draft_id

    def problem_extensions(self) -> dict[str, object]:
        return {"held_draft_id": self.held_draft_id}


@dataclass
class _Request:
    path: str
    started: float
    stream: bool = False


class RequestTracker:
    """Requests in progress, by id. Streams mark themselves when their
    response starts as ``text/event-stream``; they are not waited for."""

    #: The drain's own calls and the deployer's are never waited for.
    IGNORED_PREFIXES = ("/api/ops/drain", "/api/deploy/", "/api/health")

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._ids = itertools.count(1)
        self._live: dict[int, _Request] = {}

    def begin(self, path: str) -> int | None:
        if path.startswith(self.IGNORED_PREFIXES) or not path.startswith("/api/"):
            return None
        rid = next(self._ids)
        with self._guard:
            self._live[rid] = _Request(path, time.monotonic())
        return rid

    def mark_stream(self, rid: int | None) -> None:
        if rid is None:
            return
        with self._guard:
            req = self._live.get(rid)
            if req is not None:
                req.stream = True

    def end(self, rid: int | None) -> None:
        if rid is None:
            return
        with self._guard:
            self._live.pop(rid, None)

    def counts(self) -> tuple[int, int]:
        """``(requests, streams)`` open now."""
        with self._guard:
            streams = sum(1 for r in self._live.values() if r.stream)
            return len(self._live) - streams, streams

    def in_progress(self) -> list[tuple[str, float]]:
        """``(path, age in seconds)`` of non-stream requests in progress."""
        now = time.monotonic()
        with self._guard:
            return [(r.path, now - r.started) for r in self._live.values() if not r.stream]


class OrderGate:
    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._closed = False
        self._sending = 0

    def close(self) -> None:
        with self._guard:
            self._closed = True

    def open(self) -> None:
        with self._guard:
            self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def sending(self) -> int:
        return self._sending

    def check_open(self, message: str = ORDER_HELD_MESSAGE) -> None:
        if self._closed:
            raise ConflictError(message)

    @contextmanager
    def send(self) -> Iterator[None]:
        """Around a call that sends to a broker: refused while the gate is
        closed; counted while it runs."""
        with self._guard:
            if self._closed:
                raise ConflictError(ORDER_HELD_MESSAGE)
            self._sending += 1
        try:
            yield
        finally:
            with self._guard:
                self._sending -= 1


@dataclass
class _Stream:
    conversation_id: str
    started: float
    pause: threading.Event = field(default_factory=threading.Event)


class ChatStreams:
    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._ids = itertools.count(1)
        self._live: dict[int, _Stream] = {}
        self._draining_since: float | None = None
        #: Seconds a turn may run on after the drain began (``[deploy]
        #: chat_turn_grace_seconds``).
        self.grace_seconds = 120.0

    def open(self, conversation_id: str) -> tuple[int, threading.Event]:
        sid = next(self._ids)
        stream = _Stream(conversation_id, time.monotonic())
        with self._guard:
            self._live[sid] = stream
        return sid, stream.pause

    def close(self, sid: int) -> None:
        with self._guard:
            self._live.pop(sid, None)

    def begin_drain(self, grace_seconds: float) -> None:
        with self._guard:
            self.grace_seconds = grace_seconds
            self._draining_since = time.monotonic()

    def lift(self) -> None:
        with self._guard:
            self._draining_since = None
            for stream in self._live.values():
                stream.pause.clear()

    def tick(self) -> None:
        """After the grace period, ask every open stream to pause."""
        with self._guard:
            since = self._draining_since
            if since is None or time.monotonic() - since < self.grace_seconds:
                return
            for stream in self._live.values():
                stream.pause.set()

    def live(self) -> list[tuple[str, float]]:
        now = time.monotonic()
        with self._guard:
            return [(s.conversation_id, now - s.started) for s in self._live.values()]

    @property
    def draining(self) -> bool:
        return self._draining_since is not None
