"""``stonks ask``: one question, one answer, and a code a script can read.

The answer goes to stdout and everything about it to stderr, so a pipe gets
the answer and nothing else. In a terminal both are one page. A card that
needs a yes ends the command with its own code and the console page for it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol, TextIO

from stonks.cli_common import ExitCode
from stonks.terminal import cards
from stonks.terminal.api import ApiError, ApiUnavailableError, ChatApi, new_message_id
from stonks.terminal.events import (
    Card,
    Ended,
    Found,
    Item,
    Order,
    Person,
    Queue,
    Reset,
    Said,
    SaidEnd,
    Started,
    Step,
    TurnReader,
    queue_of,
)
from stonks.terminal.layout import Line
from stonks.terminal.screen import Pane, Progress
from stonks.terminal.transcript import Transcript

#: How long an answer may be without its app: long enough for a restart.
PATIENCE = 180.0
#: How long Ctrl+C waits for the answer to end.
_STOP_SECONDS = 5.0
_TICK = 0.25


@dataclass(frozen=True)
class Question:
    text: str
    chat: str | None = None
    model: str | None = None
    #: Offer the assistant no tool that changes anything.
    read_only: bool = False


@dataclass
class Answer:
    question: str
    text: str = ""
    state: str = "failed"
    note: str = ""
    chat_id: str = ""
    url: str = ""
    seconds: float | None = None
    steps: list[Step] = field(default_factory=list[Step])
    tables: list[Found] = field(default_factory=list[Found])
    orders: list[Order] = field(default_factory=list[Order])
    waiting: tuple[Card, ...] = ()
    end: Ended | None = None

    def as_json(self) -> dict[str, Any]:
        """The ``--json`` output. Only add keys: scripts read it."""
        end = self.end
        return {
            "question": self.question,
            "answer": self.text,
            "state": self.state,
            "note": self.note,
            "chat_id": self.chat_id,
            "url": self.url,
            "seconds": self.seconds,
            "steps": [asdict(s) for s in self.steps],
            "tables": [asdict(t) for t in self.tables],
            "suggested_orders": [{**asdict(o), "placed": False} for o in self.orders],
            "waiting": [asdict(c) for c in self.waiting],
            "changes": list(end.changes) if end else [],
            "figures": asdict(end.figures) if end and end.figures else None,
            "follow_ups": list(end.follow_ups) if end else [],
        }


class Sink(Protocol):
    """Where the answer goes."""

    def show(self, item: Item) -> None: ...
    def tail(self) -> Line: ...
    def done(self, answer: Answer) -> None: ...


class PageSink:
    """A terminal: the answer, its steps and its cards on one page."""

    def __init__(self, pane: Pane, base: str, *, blocks: bool = True) -> None:
        self._pane = pane
        self._page = Transcript(pane.write, pane.width, base=base, blocks=blocks)

    def show(self, item: Item) -> None:
        self._page.show(item)

    def tail(self) -> Line:
        return self._page.tail()

    def done(self, answer: Answer) -> None:
        width = self._pane.width()
        for card in answer.waiting:
            self._page.block("card", cards.card_lines(card, width, answer.url, chat=False))
        if self._pane.live and answer.url:
            again = f"stonks chat --chat {answer.chat_id}"
            self._page.block("link", [[("dim", "Go on with: "), ("", again)]])


class PipeSink:
    """stdout is a pipe or a file: the answer and the tables it shows as
    Markdown there, and the rest beside it."""

    def __init__(self, out: TextIO, side: Pane, base: str) -> None:
        self._out = out
        self._side = PageSink(side, base)
        self._gap = self._held = ""
        self._open = False

    def _part(self, text: str) -> None:
        text = self._held + text if self._open else text.lstrip("\n")
        whole = text.rstrip("\n")
        self._held = text[len(whole) :]  # each part ends with one line end
        if whole:
            self._out.write(("" if self._open else self._gap) + whole)
            self._out.flush()
            self._open = True

    def _end_part(self) -> None:
        if self._open:
            self._out.write("\n")
            self._out.flush()
            self._gap, self._held, self._open = "\n", "", False

    def show(self, item: Item) -> None:
        match item:
            case Said(text):
                self._part(text)
            case SaidEnd():
                self._end_part()
            case Found() if item.markdown.strip():
                self._end_part()
                self._part("\n\n".join(filter(None, [item.stamp, item.markdown.strip()])))
                self._end_part()
            case _:
                if isinstance(item, Ended):
                    self._end_part()
                self._side.show(item)

    def tail(self) -> Line:
        return []

    def done(self, answer: Answer) -> None:
        self._end_part()
        self._side.done(answer)


class JsonSink:
    """One JSON object at the end."""

    def __init__(self, out: TextIO) -> None:
        self._out = out

    def show(self, item: Item) -> None: ...

    def tail(self) -> Line:
        return []

    def done(self, answer: Answer) -> None:
        json.dump(answer.as_json(), self._out, ensure_ascii=False, indent=2)
        self._out.write("\n")
        self._out.flush()


def exit_code(error: ApiError) -> ExitCode:
    """2 when the app refused what was asked, 1 when it could not answer."""
    status = error.status or 0
    refused = 400 <= status < 500 and status not in (409, 429)
    return ExitCode.USAGE if refused else ExitCode.FAILED


class Asking:
    """One question on its way."""

    def __init__(
        self, api: ChatApi, question: Question, sink: Sink, live: Callable[[Line], None], width: int
    ) -> None:
        self._api = api
        self._question = question
        self._sink = sink
        self._live = live
        self._width = width
        self._message = new_message_id()
        self._reader = TurnReader()
        self._progress = Progress()
        self._mine = False
        self._turn: str | None = None
        self._queued: str | None = None
        self.answer = Answer(question.text)

    async def run(self) -> ExitCode:
        """Ask, show the answer and return the exit code. A problem with the
        app is an :class:`ApiError`."""
        ticker = asyncio.ensure_future(self._tick())
        try:
            await self._send()
            await self._follow()
            with contextlib.suppress(ApiError):  # else the console says "new answer"
                await self._api.seen(self.answer.chat_id, self._reader.seq)
            code = {"answered": ExitCode.OK, "waiting": ExitCode.WAITING}.get(
                self.answer.state, ExitCode.FAILED
            )
        except asyncio.CancelledError:  # Ctrl+C
            task = asyncio.current_task()
            if task is not None:
                task.uncancel()
            await self._stop()
            code = ExitCode.INTERRUPTED
        finally:
            ticker.cancel()
            self._live([])
        self._sink.done(self.answer)
        return code

    # ---- sending ----------------------------------------------------------------------

    async def _send(self) -> None:
        self._progress.set("Asking")
        api, asked = self._api, self._question
        status = await api.status()
        if not status.get("configured", True):
            raise ApiError("The assistant is off: no model server is set up.", status=503)
        if asked.chat:
            chat = await api.open(asked.chat, limit=1)
            self._reader.seq = int(chat["lastSeq"])
            if asked.model:
                await api.change(chat["id"], model=asked.model)
        else:
            chat = await api.create(model=asked.model, researchOnly=asked.read_only or None)
        self.answer.chat_id = chat["id"]
        self.answer.url = api.base_url + cards.chat_page(chat["id"])
        try:
            sent = await api.send(chat["id"], asked.text, self._message)
        except ApiError:
            if not asked.chat:  # no empty chat stays behind
                with contextlib.suppress(ApiError):
                    await api.discard(chat["id"])
            raise
        self._turn = (sent.get("turn") or {}).get("id")
        if item := sent.get("queueItem"):
            self._queued = str(item["id"])
            self._progress.set("Waiting for your other answer to finish")
            if item.get("state") == "held":
                await self._held()

    async def _held(self) -> None:
        """The chat waits for something only you can decide, so the question
        would wait too. Take it back and say so."""
        await self._withdraw()
        raise ApiError(
            f"This chat waits for you first. Open it in the console: {self.answer.url}", status=409
        )

    async def _withdraw(self) -> None:
        if self._queued is not None:
            with contextlib.suppress(ApiError):
                await self._api.withdraw(self.answer.chat_id, self._queued)

    async def _find(self) -> None:
        """Ctrl+C came before the app said what became of the question. It
        may wait in the queue, or run: then its turn started after we came."""
        chat = await self._api.open(self.answer.chat_id, limit=1)
        waiting = queue_of(chat["queue"]).items
        self._queued = next((i.id for i in waiting if i.client_id == self._message), None)
        running = chat.get("runningTurn") or {}
        new = self._question.chat is None
        if running and (new or int(running.get("startSeq") or 0) > self._reader.seq):
            self._turn = str(running["id"])
        elif new and not chat["messages"]:
            await self._api.discard(self.answer.chat_id)
            self.answer.chat_id = self.answer.url = ""

    async def _stop(self) -> None:
        with contextlib.suppress(ApiError, TimeoutError):
            async with asyncio.timeout(_STOP_SECONDS):
                if self.answer.chat_id and self._turn is None and self._queued is None:
                    await self._find()
                turn = self._reader.turn_id if self._mine else self._turn
                if turn is not None:
                    self._progress.set("Stopping")
                    await self._api.stop(turn)
                    await self._follow()
                else:
                    await self._withdraw()
        if self.answer.end is None:
            self._end(Ended("stopped", note="Stopped."))

    # ---- the answer -------------------------------------------------------------------

    async def _items(self) -> AsyncGenerator[Item, None]:
        def lost(gone: bool) -> None:
            self._progress.set("Connection lost, trying again" if gone else self._reader.status)

        events = self._api.events(
            self.answer.chat_id, self._reader.seq, lost=lost, patience=PATIENCE
        )
        async with aclosing(events):
            async for event in events:
                for item in self._reader.read(event):
                    yield item
                if self._mine:
                    self._progress.set(self._reader.status)
                self._draw()

    async def _follow(self) -> None:
        items = self._items()
        async with aclosing(items):
            async for item in items:
                match item:
                    case Person():
                        self._mine = item.client_id == self._message
                    case Queue() if not self._mine:
                        await self._wait(item)
                    case Reset("deleted"):
                        raise ApiError("This chat was deleted.")
                    case Ended() if self._mine and item.state != "paused":
                        self._end(item)
                        return
                    case _ if self._mine:
                        self._take(item)
                    case _:
                        pass
        raise ApiUnavailableError(
            f"The answer went on without this command. Read it in the console: {self.answer.url}"
        )

    async def _wait(self, queue: Queue) -> None:
        if self._queued is None:
            return
        if all(i.client_id != self._message for i in queue.items):
            raise ApiError("The question was taken out of the queue.")
        if queue.hold:
            await self._held()

    def _take(self, item: Item) -> None:
        answer = self.answer
        match item:
            case Said(text):
                answer.text += text
            case SaidEnd():
                answer.text = answer.text.rstrip() + "\n\n"
            case Step():
                answer.steps.append(item)
            case Found():
                answer.tables.append(item)
            case Order():
                answer.orders.append(item)
            case Started():
                return
            case _:
                pass
        self._sink.show(item)

    def _end(self, end: Ended) -> None:
        answer = self.answer
        answer.text = answer.text.strip()
        answer.state, answer.note, answer.seconds = end.state, end.note, end.seconds
        answer.waiting, answer.end = end.cards, end
        self._live([])
        self._sink.show(end)

    # ---- the live line ----------------------------------------------------------------

    def _draw(self) -> None:
        self._live(self._sink.tail() or self._progress.line(self._width))

    async def _tick(self) -> None:
        while True:
            self._draw()
            await asyncio.sleep(_TICK)
