"""``stonks chat``: a conversation, apart from how it is drawn.

:class:`Chat` holds one open chat of the app: it follows its events, sends
what is typed and runs the slash commands. It draws through a
:class:`ChatScreen`, so all of it is tested without a terminal.

The app keeps the chat, so nothing here can lose it: Ctrl+C stops the
answer and keeps the chat, and a message typed while an answer is written
waits in the app's own queue. No yes is ever given here. A change or an
order shows the console page that takes it.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from collections.abc import Awaitable, Callable
from contextlib import aclosing
from pathlib import Path
from typing import Any, Protocol

from stonks.terminal import cards
from stonks.terminal.api import MAX_MESSAGE, ApiError, ChatApi, new_message_id
from stonks.terminal.clean import clean, clean_line
from stonks.terminal.commands import (
    COMMANDS,
    Choice,
    Offers,
    command,
    models_of,
    pick,
    skills_of,
    typed,
)
from stonks.terminal.events import (
    Card,
    Changed,
    Ended,
    Item,
    Order,
    Person,
    Queue,
    Reset,
    Said,
    SaidEnd,
    Started,
    Titled,
    TurnReader,
    card_of,
    count,
    queue_of,
    stamp_of,
)
from stonks.terminal.layout import Line, Role, add, cut
from stonks.terminal.screen import Progress
from stonks.terminal.transcript import Transcript

#: How many messages of an old chat are written when it is opened.
_SHOWN = 6
#: Refusals that mean the card is gone.
_CARD_GONE = frozenset({"card_expired", "already_answered", "not_found"})

KEYS = (
    ("Enter", "send"),
    ("Alt+Enter", "new line"),
    ("Tab", "complete a command"),
    ("Up", "what you asked before"),
    ("Ctrl+C", "stop the answer, the chat stays"),
    ("Ctrl+D", "leave"),
)


class ChatScreen(Protocol):
    def width(self) -> int: ...

    def write(self, lines: list[Line]) -> None:
        """Add finished lines above the line you type in."""
        ...

    def refresh(self) -> None:
        """Draw :meth:`Chat.rows` again."""
        ...

    def fill(self, text: str) -> None:
        """Put ``text`` back where you type."""
        ...

    def leave(self) -> None: ...


class Chat:
    def __init__(self, api: ChatApi, screen: ChatScreen, *, blocks: bool = True) -> None:
        self._api = api
        self._screen = screen
        self._page = Transcript(screen.write, screen.width, base=api.base_url, blocks=blocks)
        self._progress = Progress()
        self._reader = TurnReader()
        self._following: asyncio.Task[None] | None = None
        self._mine: set[str] = set()
        #: Ctrl+C was pressed for the running turn.
        self._stopping = False
        self._lost = False
        self._queue = Queue((), "")
        self._card: Card | None = None
        #: Picked before the first message, sent when the chat is made.
        self._picked: dict[str, str] = {}
        #: What a new chat runs with.
        self._usual: dict[str, Any] = {}
        self.offers = Offers()
        self.id: str | None = None
        self.title = ""
        self.model = ""
        self.skill = ""
        #: The portfolio of this chat and its PAPER or LIVE stamp.
        self.portfolio = ("", "")

    # ---- what the screen draws ----------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._reader.running

    def rows(self) -> list[Line]:
        """The live lines: the row that grows, then apart from it what runs
        and what waits."""
        width = self._screen.width()
        gone: Line = [("bad", "Connection lost, trying again")] if self._lost else []
        below = [gone or self._progress.line(width), cards.queue_line(self._queue, width)]
        return [*self._page.live(), [], *(line for line in below if line)]

    def about(self) -> Line:
        """The line under the prompt: the portfolio with its stamp, so real
        money is never cut off, then this chat, its model and its skill."""
        parts = [self.title or "New chat", self.model, self.skill and f"skill {self.skill}"]
        rest = " | ".join(filter(None, parts))
        name, stamp = self.portfolio
        if not name:
            return [("dim", rest)]
        ink: Role = "live" if stamp == "LIVE" else "dim"
        spans: Line = [("dim", f"{name} "), (ink, stamp), ("dim", f" | {rest}")]
        line: Line = []
        for role, text in spans:
            add(line, role, text)
        return line

    @property
    def page(self) -> str:
        return self._api.base_url + cards.chat_page(self.id or "")

    # ---- opening ------------------------------------------------------------------------

    async def start(
        self, chat: str | None = None, *, last: bool = False, model: str | None = None
    ) -> None:
        """Greet, load what the app offers and open a chat. An error here
        ends the command."""
        status = await self._api.status()
        if not status.get("configured", True):
            raise ApiError("The assistant is off: no model server is set up.", status=503)
        for load in (self._load_models, self._load_skills):
            with contextlib.suppress(ApiError):  # only lists: the chat works without them
                await load()
        self._usual = {"model": status.get("model")}
        self._settings(self._usual)
        if last and chat is None:
            rows = await self._api.chats(limit=50)
            newest = max(rows, key=lambda c: str(c["updatedAt"]), default=None)
            chat = str(newest["id"]) if newest else None
        if chat is not None:
            await self._open(chat)
        else:
            self._page.say("New chat with the Stonks assistant. /help lists keys and commands.")
        if model is not None:
            chosen = pick(self.offers.models, model)
            if chosen is None:
                names = ", ".join(m.id for m in self.offers.models)
                raise ApiError(f"No model {model}. There is: {names}.", status=422)
            await self._set("model", chosen.id)
            self.model = chosen.name

    async def _load_models(self) -> None:
        self.offers.models = models_of(await self._api.models())

    async def _load_skills(self) -> None:
        self.offers.skills = skills_of(await self._api.skills())

    async def _open(self, chat: str) -> None:
        detail = await self._api.open(chat)
        await self._let_go()
        self.id, self.title = str(detail["id"]), clean_line(detail.get("title"), 80)
        self._settings(detail)
        running = detail.get("runningTurn")
        self._page.block("title", cards.text(self.title or "Untitled chat", self._width, "strong"))
        messages = [
            m
            for m in detail["messages"]
            if m["role"] == "user"
            or (m["role"] == "assistant" and not (running and m.get("turnId") == running["id"]))
            if str(m.get("content") or "").strip()
        ]
        if detail.get("hasMore") or len(messages) > _SHOWN:
            self._link("Earlier messages:", self.page)
        for message in messages[-_SHOWN:]:
            self._message(message)
        if waiting := int(detail.get("pendingOrders") or 0):
            orders = count(waiting, "suggested order waits", "suggested orders wait")
            self._link(f"{orders} for you:", self._api.base_url + cards.APPROVALS)
        self._queue = queue_of(detail["queue"])
        if card := detail.get("pendingInterrupt"):
            self._show_card(card_of(card))
        after = int(detail["lastSeq"])
        if running and running.get("startSeq"):
            after = int(running["startSeq"]) - 1  # the running answer from its start
        self._follow(after)

    def _message(self, message: dict[str, Any]) -> None:
        words = clean(message["content"]).strip()
        if message["role"] == "user":
            self._page.show(Person(words, "", len(message.get("attachments") or [])))
        else:
            self._page.show(Said(words))
            self._page.show(SaidEnd())

    def _settings(self, view: dict[str, Any]) -> None:
        model = str(view.get("model") or self._usual.get("model") or "")
        known = pick(self.offers.models, model)
        self.model = known.name if known else clean_line(model, 60)
        skill = view.get("skill") or {}
        self.skill = clean_line(skill.get("name"), 64)
        book = view.get("portfolio") or {}
        stamp = "" if book.get("gone") else stamp_of(book.get("stamp"))
        self.portfolio = (clean_line(book.get("name"), 30), stamp) if stamp else ("", "")

    def _fresh(self) -> None:
        """No chat is open. The next message makes one."""
        self.id, self.title, self._picked = None, "", {}
        self._settings(self._usual)

    async def _read_again(self) -> None:
        """Another device changed what this chat runs with."""
        with contextlib.suppress(ApiError):  # the answer matters more than this line
            self._settings(await self._api.open(self.id or "", limit=1))

    async def _let_go(self) -> None:
        """Stop following the open chat. An answer that runs goes on in the app."""
        if self._following is not None:
            self._following.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._following
        self._page.end_text()
        self._following, self._reader = None, TurnReader()
        self._queue, self._card = Queue((), ""), None
        self._stopping = self._lost = False
        self._progress.set(None)

    async def close(self) -> None:
        goes_on = self.running
        page = self.page
        await self._let_go()
        if goes_on:
            self._link("The answer goes on in the console:", page)

    # ---- following ----------------------------------------------------------------------

    @property
    def _width(self) -> int:
        return self._screen.width()

    def _follow(self, after: int) -> None:
        assert self.id is not None
        self._reader.seq = after
        self._following = asyncio.ensure_future(self._events(self.id, after))
        self._screen.refresh()

    def check(self) -> None:
        """Raise the error nobody expected, if one ended the following. The
        answer would just stand still otherwise."""
        task = self._following
        if task is not None and task.done() and not task.cancelled():
            task.result()

    def _on_lost(self, gone: bool) -> None:
        self._lost = gone
        self._screen.refresh()

    async def _events(self, chat: str, after: int) -> None:
        reset = ""
        try:
            async with aclosing(self._api.events(chat, after, lost=self._on_lost)) as events:
                async for event in events:
                    for item in self._reader.read(event):
                        if isinstance(item, Reset):
                            reset = item.reason
                        else:
                            await self._take(item)
                    self._screen.refresh()
        except ApiError as error:  # refused for good, the next message opens the chat again
            self._page.end_text()
            self._page.say(str(error), bad=True)
            self._following, self._reader, self._lost = None, TurnReader(), False
            self._progress.set(None)
            self._screen.refresh()
        if not reset:
            return
        self._following = None
        if reset == "deleted":
            await self._let_go()
            self._fresh()
            self._page.say("This chat was deleted. The next message starts a new one.")
        else:  # away for so long that the app no longer keeps the part in between
            await self._guard(lambda: self._open(chat))

    async def _take(self, item: Item) -> None:
        match item:
            case Started():
                self._stopping, self._card = False, None
            case Person():
                here = item.client_id in self._mine
                self._page.show(item, here=here)
            case Titled(title):
                self.title = title
            case Changed():
                await self._read_again()
            case Queue():
                self._queue = item
                if item.hold not in ("card", "question"):
                    self._card = None  # answered in the console, or it expired
                if item.hold == "stopped" and self._stopping:
                    self._stopping = False
                    await self._take_back()
            case Order(status="pending") | Order(status=""):
                self._page.show(item)
            case Order():
                pass  # an old suggestion that was already decided
            case Ended():
                self._page.show(item)
                for card in item.cards:
                    self._show_card(card)
                with contextlib.suppress(ApiError):
                    await self._api.seen(self.id or "", self._reader.seq)
            case _:
                self._page.show(item)
        self._progress.set(self._reader.status)

    def _link(self, words: str, url: str) -> None:
        self._page.block("note", cards.link(words, url, self._width))

    def _show_card(self, card: Card) -> None:
        self._card = card
        self._page.block("card", cards.card_lines(card, self._width, self.page, chat=True))

    # ---- what a person does -------------------------------------------------------------

    async def _guard(self, work: Callable[[], Awaitable[None]]) -> bool:
        """Run ``work``. A refusal is a line in the chat, never its end."""
        try:
            await work()
        except ApiError as error:
            self._page.say(str(error), bad=True)
            return False
        finally:
            self._screen.refresh()
        return True

    async def enter(self, text: str) -> None:
        """A line was typed: a command, an answer to a question or a message."""
        words = text.strip()
        if not words:
            if self._queue.items and self._queue.hold not in ("", "card", "question"):
                await self._guard(lambda: self._api.send_waiting(self.id or ""))
            return
        parts = typed(words)
        if parts is not None:
            echo = cut(f"> /{' '.join(filter(None, parts))}".split("\n")[0], self._width)
            self._page.block("command", [[("dim", echo)]])
        if parts is not None and (known := command(parts[0])) is not None:
            await self._guard(lambda: _RUN[known.name](self, parts[1]))
            return
        if parts is not None:
            skill = pick(self.offers.skills, parts[0])
            if skill is None:
                self._page.say(f"No command /{parts[0]}. /help lists them.", bad=True)
                return
            if not await self._guard(lambda: self._use_skill(skill)) or not parts[1]:
                return
            words = parts[1]
        if self._card is not None and self._card.choices:
            await self._choose(self._card, words)
            return
        if not await self._guard(lambda: self._send(words)):
            self._screen.fill(text)

    async def _send(self, words: str) -> None:
        if len(words) > MAX_MESSAGE:
            raise ApiError(
                f"This message has {len(words):,} characters. {MAX_MESSAGE:,} fit in one."
            )
        message = new_message_id()
        self._mine.add(message)
        made = self.id is None
        if made:
            chat = await self._api.create(**self._picked)
            self.id = str(chat["id"])
            self._follow(0)
        elif self._following is None:
            await self._open(self.id or "")
        try:
            await self._api.send(self.id or "", words, message)
        except ApiError:
            if made:  # no empty chat stays behind
                with contextlib.suppress(ApiError):
                    await self._api.discard(self.id or "")
                await self._let_go()
                self.id = None
            raise
        self._picked = {}  # the chat has them now

    async def _choose(self, card: Card, words: str) -> None:
        by_number = words.isdecimal() and 0 < int(words) <= len(card.choices)
        chosen = (
            card.choices[int(words) - 1]
            if by_number
            else next(
                (
                    c
                    for c in card.choices
                    if words.casefold() in (c.id.casefold(), c.label.casefold())
                ),
                None,
            )
        )
        if chosen is None:
            self._page.say(
                f"Type a number from 1 to {len(card.choices)}, or /stop to leave the question."
            )
            return

        async def choose() -> None:
            await self._answer_card(self._api.choose(card.turn_id, card.id, chosen.id))
            self._page.show(Person(chosen.label or chosen.id, ""))

        await self._guard(choose)

    async def _answer_card(self, sending: Awaitable[None]) -> None:
        try:
            await sending
        except ApiError as error:
            if error.code in _CARD_GONE:
                self._card = None
            raise
        self._card = None

    async def stop(self) -> bool:
        """Ctrl+C: stop the answer that runs. ``False`` when none does."""
        turn = self._reader.turn_id
        if turn is None:
            return False
        if not self._stopping:
            self._stopping = True
            self._progress.set("Stopping")
            if not await self._guard(lambda: self._api.stop(turn)):
                self._stopping = False  # it still runs, so the next Ctrl+C tries again
                self._progress.set(self._reader.status)
                self._screen.refresh()
        return True

    async def _take_back(self) -> None:
        """The messages that waited behind a stopped answer come back to
        where you type, so none is sent by surprise and none is lost."""

        async def back() -> None:
            waiting = await self._api.take_back(self.id or "")
            if waiting:
                self._screen.fill("\n\n".join(waiting))

        await self._guard(back)

    # ---- commands -----------------------------------------------------------------------

    async def _help(self, _: str) -> None:
        def rows(pairs: list[tuple[str, str]]) -> list[Line]:
            return cards.fields(pairs, self._width)

        named = [(f"/{c.name}" + (f" [{c.takes}]" if c.takes else ""), c.about) for c in COMMANDS]
        self._page.block("help", [[("strong", "Commands")], *rows(named)])
        self._page.block("keys", [[("strong", "Keys")], *rows(list(KEYS))])
        if self.offers.skills:
            words = "A skill is a command too: " + ", ".join(
                f"/{s.name}" for s in self.offers.skills[:8]
            )
            self._page.block("note", cards.text(words, self._width, "dim"))

    async def _new(self, _: str) -> None:
        await self._let_go()
        self._fresh()
        self._page.say("New chat. The one before stays in /chats.")

    async def _chats(self, words: str) -> None:
        listed = self.offers.chats
        if words.isdecimal() and 0 < int(words) <= len(listed):
            await self._open(listed[int(words) - 1].id)
            return
        if re.fullmatch(r"cnv_\w+", words):
            await self._open(words)
            return
        rows = await self._api.chats(words)
        self.offers.chats = [
            Choice(str(c["id"]), clean_line(c.get("title"), 60) or "Untitled chat", _state(c))
            for c in rows
        ]
        self._list([(c.name, c.about) for c in self.offers.chats], "No chat found.")

    async def _search(self, words: str) -> None:
        if not words:
            self._page.say("Type what to look for: /search dividends")
            return
        hits = await self._api.search(words)
        self.offers.chats = [
            Choice(
                str(h["conversationId"]),
                clean_line(h.get("conversationTitle"), 60) or "Untitled chat",
            )
            for h in hits
        ]
        found = [clean_line(h.get("snippet"), 300) for h in hits]
        names = [c.name for c in self.offers.chats]
        self._list(list(zip(names, found, strict=True)), "Nothing found in your chats.")

    def _list(self, rows: list[tuple[str, str]], nothing: str) -> None:
        if not rows:
            self._page.say(nothing)
            return
        hint: Line = [("dim", "Open one with /chats and its number.")]
        self._page.block("list", [*cards.numbered(rows, self._width), hint])

    async def _model(self, words: str) -> None:
        await self._load_models()
        if not words:
            rows = [(m.id, ", ".join(filter(None, [m.name, m.about]))) for m in self.offers.models]
            self._page.block("list", cards.fields(rows, self._width))
            self._page.say("Pick one for this chat with /model and its name.")
            return
        model = pick(self.offers.models, words)
        if model is None:
            self._page.say(f"No model {words}. /model lists them.", bad=True)
            return
        await self._set("model", model.id)
        self.model = model.name
        self._page.say(f"This chat uses {model.name} from the next message on.")

    async def _skills(self, words: str) -> None:
        await self._load_skills()
        if not words:
            rows = [(f"/{s.name}", s.about) for s in self.offers.skills]
            self._page.block("list", cards.fields(rows, self._width))
            self._page.say("Pick one for this chat with its name, or leave it with /skills none.")
            return
        if words.casefold() == "none":
            await self._set("skillId", None)
            self.skill = ""
            self._page.say("This chat runs without a skill.")
            return
        skill = pick(self.offers.skills, words)
        if skill is None:
            self._page.say(f"No skill {words}. /skills lists them.", bad=True)
            return
        await self._use_skill(skill)

    async def _use_skill(self, skill: Choice) -> None:
        await self._set("skillId", skill.id)
        self.skill = skill.name
        self._page.say(f"This chat follows the skill {skill.name}.")

    async def _set(self, key: str, value: str | None) -> None:
        """Keep a choice on the chat, or for the first message of a new one."""
        if self.id is not None:
            cleared = {"clearSkill": True} if value is None else {key: value}
            await self._api.change(self.id, **cleared)
        elif value is None:
            self._picked.pop(key, None)
        else:
            self._picked[key] = value

    async def _stop_command(self, _: str) -> None:
        if await self.stop():
            return
        if (card := self._card) is not None:
            asks = card.kind == "question"
            await self._answer_card(self._api.say_no(card.turn_id, card.id, question=asks))
            self._page.say("Question skipped." if asks else "You said no.")
        elif self._queue.items:
            await self._take_back()
        else:
            self._page.say("Nothing runs now.")

    async def _export(self, words: str) -> None:
        if self.id is None:
            self._page.say("This chat is still empty.")
            return
        path = _export_path(words, self.title)
        kind = "json" if path.suffix.lower() == ".json" else "md"
        self._page.say(_save(path, await self._api.export(self.id, kind)))

    async def _quit(self, _: str) -> None:
        self._screen.leave()


def _state(chat: dict[str, Any]) -> str:
    """What a list says beside a chat's name."""
    if chat.get("running"):
        return "answering now"
    if chat.get("waitingCard"):
        return "waits for you"
    if orders := int(chat.get("pendingOrders") or 0):
        return count(orders, "suggested order")
    return str(chat.get("updatedAt") or "")[:10]


def _export_path(words: str, title: str) -> Path:
    """The file ``words`` name, else one from the title that is not there yet."""
    if words:
        return Path(words).expanduser()
    stem = re.sub(r"[^\w-]+", "-", cut(title, 50).casefold()).strip("-_") or "chat"
    path, n = Path(f"{stem}.md"), 1
    while path.exists():
        n += 1
        path = Path(f"{stem}-{n}.md")
    return path


def _save(path: Path, text: str) -> str:
    """Write a new file and say how it went. A file that is there stays."""
    try:
        with path.open("x", encoding="utf-8", newline="\n") as file:
            file.write(text)
    except FileExistsError:
        return f"{path} is already there. Give another name."
    except OSError as error:
        return f"Could not write {path}: {error.strerror or error}"
    return f"Saved to {path.resolve()}"


# pyright: reportPrivateUsage=false
_RUN: dict[str, Callable[[Chat, str], Awaitable[None]]] = {
    "help": Chat._help,
    "new": Chat._new,
    "chats": Chat._chats,
    "search": Chat._search,
    "model": Chat._model,
    "skills": Chat._skills,
    "stop": Chat._stop_command,
    "export": Chat._export,
    "quit": Chat._quit,
}
