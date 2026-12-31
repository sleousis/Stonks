"""The chat routes of the app in memory, for the terminal commands.

It keeps what the real routes keep: numbered events that replay after
``after``, one turn at a time, a queue with a hold, and cards. What a turn
streams is scripted. ``tests/integration/app/multiuser/test_terminal_chat.py``
runs the same commands against the real app.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx2

from stonks.terminal.api import ChatApi

BASE = "http://127.0.0.1:8000"
CREATE = "POST /api/assistant/conversations"
TOKEN = "stk_secret_token"

Event = dict[str, Any]


def custom(name: str, value: Any) -> Event:
    return {"type": "CUSTOM", "name": f"stonks.{name}", "value": value}


def said(*pieces: str, message: int = 12) -> list[Event]:
    return [
        *({"type": "TEXT_MESSAGE_CONTENT", "messageId": message, "delta": p} for p in pieces),
        {"type": "TEXT_MESSAGE_END", "messageId": message},
    ]


def step(label: str, detail: str = "", status: str = "done", **more: Any) -> Event:
    value = {"toolCallId": label, "tool": "get_it", "label": label, "argsSummary": detail}
    return custom("tool_meta", {**value, "status": status, "badge": "reads", **more})


def finished(ending: str = "answered") -> Event:
    return {"type": "RUN_FINISHED", "outcome": "success", "result": {"ending": ending}}


def waits(reason: str, payload: Event, card: str = "int_1") -> Event:
    interrupt = {"id": card, "reason": reason, "toolCallId": "call_9", "payload": payload}
    return {"type": "RUN_FINISHED", "outcome": "interrupt", "interrupts": [interrupt]}


CONFIRM = waits(
    "confirm",
    {"label": "Price alert", "lines": [{"label": "When", "value": "above 200.00 USD"}]},
)
QUESTION = waits(
    "question",
    {
        "prompt": "Which listing do you mean?",
        "kind": "choices",
        "choices": [
            {"id": "SAP.XETRA", "label": "SAP SE", "detail": "XETRA, EUR"},
            {"id": "SAP.US", "label": "SAP SE ADR", "detail": "NYSE, USD"},
        ],
    },
)


async def until(there: Callable[[], object], seen: Callable[[], str] = str) -> None:
    """Return when ``there`` holds. After 5 s it fails with what was ``seen``."""
    try:
        async with asyncio.timeout(5):
            while not there():  # noqa: ASYNC110
                await asyncio.sleep(0.005)
    except TimeoutError:
        raise AssertionError(f"it never came, instead:\n{seen()}") from None


@dataclass
class Turn:
    """What one turn streams. With ``gate`` it holds before its last event."""

    events: list[Event] = field(default_factory=lambda: [*said("Fine."), finished()])
    gate: asyncio.Event | None = None


@dataclass
class Chat:
    id: str
    title: str = ""
    log: list[Event] = field(default_factory=list[Event])
    queue: list[Event] = field(default_factory=list[Event])
    hold: str | None = None
    running: str | None = None
    start_seq: int = 0
    card: Event | None = None
    messages: list[Event] = field(default_factory=list[Event])
    settings: Event = field(default_factory=dict[str, Any])
    grown: asyncio.Event = field(default_factory=asyncio.Event)
    stop: asyncio.Event = field(default_factory=asyncio.Event)


class FakeApp:
    def __init__(self, *turns: Turn) -> None:
        self.turns = list(turns)
        self.chats: dict[str, Chat] = {}
        self.calls: list[tuple[str, str, Any]] = []
        #: ``"METHOD path"`` to answer with a problem (or raise) instead.
        self.refuse: dict[str, tuple[int, Event] | Exception] = {}
        #: A message gets no reply: it was ``taken``, or it is ``lost``.
        self.no_reply = ""
        #: Break the stream once after this many events.
        self.cut_after: int | None = None
        self.models = [
            {"id": "qwen", "label": "Qwen3 14B", "state": "loaded", "state_text": "Loaded"},
            {"id": "gemma", "label": "Gemma", "state": "loadable", "state_text": "About 9 s"},
        ]
        self.skills = [
            {"id": "sk_1", "name": "portfolio-review", "description": "Look at one book"},
        ]
        self._ids = 0
        self._tasks: set[asyncio.Task[None]] = set()

    # ---- the client -------------------------------------------------------------------

    def api(self, **options: Any) -> ChatApi:
        transport = httpx2.MockTransport(self._handle)
        return ChatApi(BASE, token=TOKEN, transport=transport, **{"pause": 0.0, **options})

    def sent(self, method: str, ending: str) -> list[Any]:
        """The bodies of every call to a path that ends like this."""
        return [b for m, p, b in self.calls if m == method and p.endswith(ending)]

    # ---- the chats --------------------------------------------------------------------

    def _id(self, kind: str) -> str:
        self._ids += 1
        return f"{kind}_{self._ids}"

    def chat(self, title: str = "", **values: Any) -> Chat:
        chat = Chat(self._id("cnv"), title, **values)
        self.chats[chat.id] = chat
        return chat

    def emit(self, chat: Chat, *events: Event) -> None:
        for event in events:
            chat.log.append({**event, "seq": len(chat.log) + 1})
        chat.grown.set()
        chat.grown = asyncio.Event()

    def _queue(self, chat: Chat) -> Event:
        state = "held" if chat.hold else "queued"
        return {"items": [{**i, "state": state} for i in chat.queue], "hold": chat.hold}

    def start(self, chat: Chat, text: str, client_id: str) -> str:
        chat.running = self._id("trn")
        chat.stop = asyncio.Event()
        turn = self.turns.pop(0) if self.turns else Turn()
        chat.messages.append({"id": len(chat.messages) + 1, "role": "user", "content": text})
        if not chat.title:
            chat.title = text[:40]
            self.emit(chat, custom("conversation", {"title": chat.title}))
        self.emit(chat, custom("user_message", {"text": text, "clientMessageId": client_id}))
        chat.start_seq = len(chat.log) + 1
        self.emit(chat, {"type": "RUN_STARTED", "runId": chat.running})
        self._go(self._run(chat, chat.running, turn))
        return chat.running

    def _go(self, work: Any) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, chat: Chat, turn_id: str, turn: Turn) -> None:
        *body, last = turn.events
        for event in body:
            self.emit(chat, event)
            await asyncio.sleep(0)
        if turn.gate is not None:
            opened = asyncio.ensure_future(turn.gate.wait())
            stopped = asyncio.ensure_future(chat.stop.wait())
            await asyncio.wait({opened, stopped}, return_when=asyncio.FIRST_COMPLETED)
            opened.cancel()
            stopped.cancel()
        ending = finished("stopped") if chat.stop.is_set() else last
        text = "".join(e.get("delta", "") for e in body)
        chat.messages.append({"id": len(chat.messages) + 1, "role": "assistant", "content": text})
        chat.running = None
        self.emit(chat, {**ending, "runId": turn_id})
        if ending.get("interrupts"):
            chat.card = {**ending["interrupts"][0], "turnId": turn_id}
            reason = chat.card["reason"]
            chat.hold = "card" if reason == "confirm" else "question"
            self.emit(chat, custom("queue", self._queue(chat)))
        elif chat.queue and ending["result"]["ending"] == "stopped":
            chat.hold = "stopped"
            self.emit(chat, custom("queue", self._queue(chat)))
        elif chat.queue:
            self._next(chat)

    def _next(self, chat: Chat) -> None:
        if not chat.queue or chat.running or chat.hold:
            return
        item = chat.queue.pop(0)
        self.start(chat, item["text"], item["clientMessageId"])
        self.emit(chat, custom("queue", self._queue(chat)))

    # ---- the routes -------------------------------------------------------------------

    async def _handle(self, request: httpx2.Request) -> httpx2.Response:
        method, path = request.method, request.url.path
        body = json.loads(request.content) if request.content else None
        params = dict(request.url.params)
        self.calls.append((method, path, body if body is not None else params))
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        refused = self.refuse.get(f"{method} {path}")
        if isinstance(refused, Exception):
            raise refused
        if refused is not None:
            return httpx2.Response(refused[0], json=refused[1])
        for (verb, pattern), route in ROUTES.items():
            match = re.fullmatch(pattern, path)
            if match and verb == method:
                found = [self.chats.get(g, g) for g in match.groups()]
                if any(isinstance(f, str) and f.startswith("cnv_") for f in found):
                    break
                if self.no_reply and path.endswith("/messages"):
                    if self.no_reply == "taken":
                        route(self, *found, body=body, params=params)
                    await asyncio.Event().wait()
                return route(self, *found, body=body, params=params)
        return httpx2.Response(404, json={"title": "Not found", "detail": "No such chat."})

    def _status(self, **_: Any) -> httpx2.Response:
        return httpx2.Response(200, json={"configured": True, "model": "Qwen3 14B"})

    def _model(self, **_: Any) -> httpx2.Response:
        return httpx2.Response(200, json={"models": self.models})

    def _skills(self, **_: Any) -> httpx2.Response:
        return httpx2.Response(200, json=self.skills)

    def _history(self, **_: Any) -> httpx2.Response:
        return httpx2.Response(200, json={"items": [{"text": "asked before"}]})

    def _list(self, *, params: Event, **_: Any) -> httpx2.Response:
        words = params.get("q", "").lower()
        items = [self._view(c) for c in self.chats.values() if words in c.title.lower()]
        return httpx2.Response(200, json={"items": items})

    def _search(self, *, params: Event, **_: Any) -> httpx2.Response:
        hits = [
            {
                "conversationId": c.id,
                "conversationTitle": c.title,
                "messageId": m["id"],
                "snippet": m["content"],
            }
            for c in self.chats.values()
            for m in c.messages
            if params["q"].lower() in m["content"].lower()
        ]
        return httpx2.Response(200, json={"items": hits})

    def _create(self, *, body: Event, **_: Any) -> httpx2.Response:
        chat = self.chat(settings=dict(body))
        return httpx2.Response(201, json=self._view(chat))

    def _view(self, chat: Chat) -> Event:
        model = chat.settings.get("model")
        skill = chat.settings.get("skillId")
        return {
            "id": chat.id,
            "title": chat.title,
            "running": chat.running is not None,
            "model": model,
            "skill": {"id": skill, "name": "portfolio-review"} if skill else None,
            "portfolio": chat.settings.get("portfolio"),
            "waitingCard": chat.card is not None,
            "pendingOrders": 0,
            "lastSeq": len(chat.log),
            "updatedAt": "2026-12-24T18:00:00Z",
        }

    def _open(self, chat: Chat, **_: Any) -> httpx2.Response:
        started = chat.start_seq if chat.start_seq <= len(chat.log) else None
        running = {"id": chat.running, "startSeq": started} if chat.running else None
        detail = {
            **self._view(chat),
            "messages": chat.messages,
            "queue": self._queue(chat),
            "pendingInterrupt": chat.card,
            "runningTurn": running,
        }
        return httpx2.Response(200, json=detail)

    def _change(self, chat: Chat, *, body: Event, **_: Any) -> httpx2.Response:
        chat.settings.update(body)
        return httpx2.Response(200, json=self._view(chat))

    def _delete(self, chat: Chat, **_: Any) -> httpx2.Response:
        del self.chats[chat.id]
        return httpx2.Response(204)

    def _nothing(self, *_: Any, **__: Any) -> httpx2.Response:
        return httpx2.Response(204)

    def _export(self, chat: Chat, *, params: Event, **_: Any) -> httpx2.Response:
        if params["format"] == "json":
            return httpx2.Response(200, json={"title": chat.title})
        return httpx2.Response(200, text=f"# {chat.title}\n\n\x1b[31mred\x1b[0m\n")

    def _send(self, chat: Chat, *, body: Event, **_: Any) -> httpx2.Response:
        text, client_id = body["text"], body["clientMessageId"]
        if chat.running or chat.queue or chat.hold:
            item = {"id": self._id("aq"), "text": text, "clientMessageId": client_id}
            chat.queue.append(item)
            self.emit(chat, custom("queue", self._queue(chat)))
            row = self._queue(chat)["items"][-1]
            return httpx2.Response(202, json={"queueItem": row})
        turn = self.start(chat, text, client_id)
        return httpx2.Response(202, json={"turn": {"id": turn}})

    def _stop(self, turn: str, **_: Any) -> httpx2.Response:
        for chat in self.chats.values():
            if chat.running == turn:
                chat.stop.set()
        return httpx2.Response(202, json={"turnId": turn, "stopping": True})

    def _resume(self, turn: str, *, body: Event, **_: Any) -> httpx2.Response:
        chat = next(c for c in self.chats.values() if c.card and c.card["turnId"] == turn)
        chat.card = chat.hold = None
        chat.running = self._id("trn")
        self.emit(chat, {"type": "RUN_STARTED", "runId": chat.running})
        script = self.turns.pop(0) if self.turns else Turn()
        self._go(self._run(chat, chat.running, script))
        return httpx2.Response(202, json={"turn": {"id": chat.running}})

    def _return(self, chat: Chat, **_: Any) -> httpx2.Response:
        items, chat.queue, chat.hold = self._queue(chat)["items"], [], None
        self.emit(chat, custom("queue", self._queue(chat)))
        return httpx2.Response(200, json=items)

    def _withdraw(self, chat: Chat, item: str, **_: Any) -> httpx2.Response:
        chat.queue = [i for i in chat.queue if i["id"] != item]
        self.emit(chat, custom("queue", self._queue(chat)))
        return httpx2.Response(204)

    def _release(self, chat: Chat, **_: Any) -> httpx2.Response:
        chat.hold = None
        self._next(chat)
        return httpx2.Response(204)

    def _events(self, chat: Chat, *, params: Event, **_: Any) -> httpx2.Response:
        return httpx2.Response(200, content=self._stream(chat, int(params["after"])))

    async def _stream(self, chat: Chat, after: int) -> AsyncIterator[bytes]:
        beat = json.dumps(custom("heartbeat", {"serverTime": 1}))
        yield f"data: {beat}\n\n".encode()
        count = 0
        while True:
            grown = chat.grown
            for event in chat.log[after:]:
                after = event["seq"]
                yield f"id: {after}\ndata: {json.dumps(event)}\n\n".encode()
                count += 1
                if self.cut_after is not None and count >= self.cut_after:
                    self.cut_after = None
                    raise httpx2.ReadError("cut")
                if event.get("name") == "stonks.reset":
                    return
            await grown.wait()


_CHAT = r"/api/assistant/conversations/([\w-]+)"
ROUTES: dict[tuple[str, str], Callable[..., httpx2.Response]] = {
    ("GET", "/api/assistant/status"): FakeApp._status,
    ("GET", "/api/assistant/model"): FakeApp._model,
    ("GET", "/api/assistant/skills"): FakeApp._skills,
    ("GET", "/api/assistant/prompt-history"): FakeApp._history,
    ("GET", "/api/assistant/search"): FakeApp._search,
    ("GET", "/api/assistant/conversations"): FakeApp._list,
    ("POST", "/api/assistant/conversations"): FakeApp._create,
    ("GET", _CHAT): FakeApp._open,
    ("PATCH", _CHAT): FakeApp._change,
    ("DELETE", _CHAT): FakeApp._delete,
    ("PUT", f"{_CHAT}/seen"): FakeApp._nothing,
    ("GET", f"{_CHAT}/export"): FakeApp._export,
    ("GET", f"{_CHAT}/events"): FakeApp._events,
    ("POST", f"{_CHAT}/messages"): FakeApp._send,
    ("POST", f"{_CHAT}/queue/return"): FakeApp._return,
    ("POST", f"{_CHAT}/queue/release"): FakeApp._release,
    ("DELETE", f"{_CHAT}/queue/(aq_[0-9]+)"): FakeApp._withdraw,
    ("POST", r"/api/assistant/turns/([\w-]+)/stop"): FakeApp._stop,
    ("POST", r"/api/assistant/turns/([\w-]+)/resume"): FakeApp._resume,
}
