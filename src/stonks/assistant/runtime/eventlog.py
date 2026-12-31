"""The per-conversation event log (design section 6.1).

Every chat event becomes one or more wire events (the encoder is injected:
AG-UI in the API layer). Each wire event gets the conversation's next
``seq``, is stored in ``assistant_events`` and pushed to every live
subscriber. A reconnecting client replays everything after its
``Last-Event-ID`` from the store, then follows live events.

- Text and reasoning deltas are coalesced: flushed at most every 50 ms or
  2 KB, and before any other event of the conversation.
- A subscriber has a bounded buffer (1000 events). One that falls behind is
  dropped; it reconnects with ``Last-Event-ID`` and replays.
- Events of a finished run expire after the reattach window; ``sweep``
  deletes expired rows. A client asking from before the oldest stored event
  gets one ``stonks.reset`` event and refetches the conversation.

All methods run on the event loop thread.
"""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import anyio
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream

from stonks.assistant.chat_store import StateFactory, now_iso
from stonks.assistant.events import ChatEvent
from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger

_log = get_logger("stonks.assistant.eventlog")

#: ``(event, thread_id) -> wire events`` (without seq and timestamp).
Encoder = Callable[[ChatEvent, str], list[dict[str, Any]]]

FLUSH_SECONDS = 0.05
FLUSH_CHARS = 2048
SUBSCRIBER_BUFFER = 1000
_DELTAS = ("text_delta", "reasoning_delta")


@dataclass
class _Pending:
    kind: str
    run_id: str | None
    message_id: int
    parts: list[str] = field(default_factory=list[str])
    size: int = 0
    since: float = 0.0


class _Subscriber:
    def __init__(self, send: MemoryObjectSendStream[dict[str, Any]]) -> None:
        self.send = send
        self.dropped = False


class EventLog:
    def __init__(
        self,
        state_factory: StateFactory,
        encoder: Encoder,
        *,
        reattach_window_seconds: Callable[[], float] = lambda: 300.0,
        monotonic: Callable[[], float] = time.monotonic,
        wall_ms: Callable[[], int] = lambda: int(time.time() * 1000),
    ) -> None:
        self._state = state_factory
        self._encode = encoder
        self._window = reattach_window_seconds
        self._mono = monotonic
        self._wall_ms = wall_ms
        self._subs: dict[str, set[_Subscriber]] = {}
        self._pending: dict[str, _Pending] = {}

    # ---- writing ----------------------------------------------------------------

    def append(self, conversation_id: str, event: ChatEvent) -> list[int]:
        """Store and publish ``event``; the seqs it got (none while a delta
        is held back for coalescing)."""
        if event.kind in _DELTAS:
            return self._buffer(conversation_id, event)
        seqs = self.flush(conversation_id)
        return seqs + self._write(conversation_id, event)

    def _buffer(self, conversation_id: str, event: ChatEvent) -> list[int]:
        mid = int(event.data["messageId"])
        held = self._pending.get(conversation_id)
        seqs: list[int] = []
        if held is not None and (held.kind != event.kind or held.message_id != mid):
            seqs = self.flush(conversation_id)
            held = None
        if held is None:
            held = _Pending(event.kind, event.run_id, mid, since=self._mono())
            self._pending[conversation_id] = held
        delta = str(event.data["delta"])
        held.parts.append(delta)
        held.size += len(delta)
        if held.size >= FLUSH_CHARS or self._mono() - held.since >= FLUSH_SECONDS:
            seqs += self.flush(conversation_id)
        return seqs

    def flush(self, conversation_id: str) -> list[int]:
        """Write a held-back delta of this conversation now."""
        held = self._pending.pop(conversation_id, None)
        if held is None or not held.parts:
            return []
        merged = ChatEvent(
            held.kind,  # type: ignore[arg-type]
            {"messageId": held.message_id, "delta": "".join(held.parts)},
            run_id=held.run_id,
        )
        return self._write(conversation_id, merged)

    def flush_due(self) -> None:
        """Flush every held delta older than the flush interval."""
        now = self._mono()
        for cid, held in list(self._pending.items()):
            if now - held.since >= FLUSH_SECONDS:
                self.flush(cid)

    def _write(self, conversation_id: str, event: ChatEvent) -> list[int]:
        wires = self._encode(event, conversation_id)
        if not wires:
            return []
        ts = self._wall_ms()
        created = now_iso()
        expires = None
        if event.run_id is None:
            expires = _plus(created, self._window())
        stored: list[dict[str, Any]] = []
        with self._state() as state, state.transaction():
            row = state.sql(
                "SELECT last_seq FROM assistant_conversations WHERE id = ?", [conversation_id]
            )
            if not row:
                return []
            seq = int(row[0]["last_seq"])
            for wire in wires:
                seq += 1
                body = {**wire, "seq": seq, "timestamp": ts}
                state.execute(
                    "INSERT INTO assistant_events (conversation_id, seq, run_id, type,"
                    " payload_json, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [
                        conversation_id,
                        seq,
                        event.run_id,
                        str(body.get("type")),
                        json.dumps(body, default=str, separators=(",", ":")),
                        created,
                        expires,
                    ],
                )
                stored.append(body)
            state.execute(
                "UPDATE assistant_conversations SET last_seq = ? WHERE id = ?",
                [seq, conversation_id],
            )
        for body in stored:
            self._publish(conversation_id, body)
        return [int(b["seq"]) for b in stored]

    def seal_run(self, conversation_id: str, run_id: str) -> None:
        """A run ended: its events expire after the reattach window."""
        self.flush(conversation_id)
        with self._state() as state:
            state.execute(
                "UPDATE assistant_events SET expires_at = ? WHERE conversation_id = ?"
                " AND run_id = ? AND expires_at IS NULL",
                [_plus(now_iso(), self._window()), conversation_id, run_id],
            )

    def sweep(self, now: datetime | None = None) -> int:
        """Delete expired events; how many."""
        with self._state() as state:
            cur = state.execute(
                "DELETE FROM assistant_events WHERE expires_at IS NOT NULL AND expires_at < ?",
                [now_iso(now)],
            )
        return int(cur.rowcount or 0)

    # ---- reading ---------------------------------------------------------------

    def last_seq(self, conversation_id: str) -> int:
        with self._state() as state:
            row = state.sql(
                "SELECT last_seq FROM assistant_conversations WHERE id = ?", [conversation_id]
            )
        return int(row[0]["last_seq"]) if row else 0

    def replay(self, conversation_id: str, after_seq: int) -> list[dict[str, Any]] | None:
        """Stored events after ``after_seq``; None when some were swept
        (the client must refetch and reset)."""
        with self._state() as state:
            rows = state.sql(
                "SELECT seq, payload_json FROM assistant_events WHERE conversation_id = ?"
                " AND seq > ? ORDER BY seq",
                [conversation_id, after_seq],
            )
            last = state.sql(
                "SELECT last_seq FROM assistant_conversations WHERE id = ?", [conversation_id]
            )
        last_seq = int(last[0]["last_seq"]) if last else 0
        if after_seq >= last_seq:
            return []
        if not rows or int(rows[0]["seq"]) != after_seq + 1:
            return None
        return [json.loads(r["payload_json"]) for r in rows]

    def subscriber_count(self, conversation_id: str) -> int:
        return len(self._subs.get(conversation_id, ()))

    def visible_count(self, owner_conversations: list[str]) -> int:
        return sum(self.subscriber_count(c) for c in owner_conversations)

    def open(self, conversation_id: str, after_seq: int | None) -> Subscription:
        """Subscribe, then read the replay: nothing between the two is lost.
        ``after_seq`` None: only new events."""
        send, receive = anyio.create_memory_object_stream[dict[str, Any]](SUBSCRIBER_BUFFER)
        sub = _Subscriber(send)
        self._subs.setdefault(conversation_id, set()).add(sub)
        self.flush(conversation_id)
        initial: list[dict[str, Any]] = []
        sent = self.last_seq(conversation_id) if after_seq is None else after_seq
        if after_seq is not None:
            replayed = self.replay(conversation_id, after_seq)
            if replayed is None:
                initial.append(
                    {
                        "type": "CUSTOM",
                        "name": "stonks.reset",
                        "value": {"reason": "buffer_expired"},
                        "timestamp": self._wall_ms(),
                    }
                )
                sent = self.last_seq(conversation_id)
            else:
                initial.extend(replayed)
                if replayed:
                    sent = int(replayed[-1]["seq"])
        return Subscription(self, conversation_id, sub, receive, initial, sent)

    async def subscribe(
        self, conversation_id: str, after_seq: int | None
    ) -> AsyncIterator[dict[str, Any]]:
        """Replay after ``after_seq``, then follow (a simple iterator for tests)."""
        sub = self.open(conversation_id, after_seq)
        try:
            while True:
                body = await sub.next(wait_seconds=None)
                if body is None:
                    return
                yield body
        finally:
            sub.close()

    def _detach(self, conversation_id: str, sub: _Subscriber) -> None:
        self._subs.get(conversation_id, set()).discard(sub)
        sub.send.close()

    def close_conversation(self, conversation_id: str) -> None:
        """A deleted chat: every subscriber gets a reset and is closed."""
        body = {
            "type": "CUSTOM",
            "name": "stonks.reset",
            "value": {"reason": "deleted"},
            "timestamp": self._wall_ms(),
        }
        for sub in list(self._subs.get(conversation_id, ())):
            with contextlib.suppress(
                anyio.WouldBlock, anyio.BrokenResourceError, anyio.ClosedResourceError
            ):
                sub.send.send_nowait(body)
            sub.send.close()

    def _publish(self, conversation_id: str, body: dict[str, Any]) -> None:
        for sub in list(self._subs.get(conversation_id, ())):
            try:
                sub.send.send_nowait(body)
            except anyio.WouldBlock:
                # too slow: drop it; it reconnects with Last-Event-ID
                sub.dropped = True
                sub.send.close()
                self._subs[conversation_id].discard(sub)
            except (anyio.BrokenResourceError, anyio.ClosedResourceError):
                self._subs[conversation_id].discard(sub)


class Subscription:
    """One reader of a conversation's events: the replay first, then live."""

    def __init__(
        self,
        log: EventLog,
        conversation_id: str,
        sub: _Subscriber,
        receive: MemoryObjectReceiveStream[dict[str, Any]],
        initial: list[dict[str, Any]],
        sent: int,
    ) -> None:
        self._log = log
        self._cid = conversation_id
        self._sub = sub
        self._receive = receive
        self._initial = list(initial)
        self._sent = sent
        self.closed = False

    @property
    def dropped(self) -> bool:
        return self._sub.dropped

    async def next(self, wait_seconds: float | None) -> dict[str, Any] | None:
        """The next event; None at the end of the stream. Raises
        ``TimeoutError`` when nothing came within ``wait_seconds``."""
        if self._initial:
            return self._initial.pop(0)
        if self.closed:
            return None
        while True:
            try:
                if wait_seconds is None:
                    body = await self._receive.receive()
                else:
                    with anyio.fail_after(wait_seconds):
                        body = await self._receive.receive()
            except (anyio.EndOfStream, anyio.ClosedResourceError):
                self.closed = True
                return None
            seq = int(body.get("seq", 0) or 0)
            if seq and seq <= self._sent:
                continue
            self._sent = max(self._sent, seq)
            if body.get("name") == "stonks.reset":
                self.closed = True
            return body

    def close(self) -> None:
        self._log._detach(self._cid, self._sub)  # pyright: ignore[reportPrivateUsage]
        self._receive.close()


def _plus(iso: str, seconds: float) -> str:
    return now_iso(datetime.fromisoformat(iso) + timedelta(seconds=seconds))


def epoch_ms_now() -> int:
    return int(SYSTEM_CLOCK.now().timestamp() * 1000)
