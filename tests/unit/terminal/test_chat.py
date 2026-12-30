"""A conversation in the terminal, without the terminal (REQ-API-CLI-19,
REQ-API-CLI-21, REQ-API-CLI-23)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest

from stonks.terminal.api import ApiError
from stonks.terminal.chat import Chat
from stonks.terminal.commands import COMMANDS
from stonks.terminal.layout import Line, plain
from tests.unit.terminal.fake_app import (
    BASE,
    CONFIRM,
    CREATE,
    QUESTION,
    FakeApp,
    Turn,
    custom,
    finished,
    said,
    step,
    until,
)


class Screen:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.filled = ""
        self.left = False

    def width(self) -> int:
        return 80

    def write(self, lines: list[Line]) -> None:
        self.lines += [plain(line).rstrip() for line in lines]

    def refresh(self) -> None: ...

    def fill(self, text: str) -> None:
        self.filled = text

    def leave(self) -> None:
        self.left = True


class Desk:
    """One open ``stonks chat`` on a fake app."""

    def __init__(self, *turns: Turn, app: FakeApp | None = None) -> None:
        self.app = app or FakeApp(*turns)
        self.screen = Screen()
        self.chat: Chat = None  # type: ignore[assignment]

    @property
    def text(self) -> str:
        return "\n".join(self.screen.lines)

    async def until(self, words: str | Callable[[], Any]) -> None:
        there = (lambda: words in self.text) if isinstance(words, str) else words
        await until(there, lambda: self.text)


def desk(
    *turns: Turn, app: FakeApp | None = None, **start: Any
) -> Callable[[Callable[[Desk], Awaitable[None]]], Desk]:
    def with_desk(work: Callable[[Desk], Awaitable[None]]) -> Desk:
        async def go() -> Desk:
            d = Desk(*turns, app=app)
            async with d.app.api() as api:
                d.chat = Chat(api, d.screen)
                await d.chat.start(**start)
                await asyncio.wait_for(work(d), 10)
                await d.chat.close()
            return d

        return asyncio.run(go())

    return with_desk


def test_a_question_makes_the_chat_and_the_answer_scrolls_by() -> None:
    @desk(Turn([step("Positions", "Main book"), *said("It is ", "**fine**."), finished()]))
    async def d(d: Desk) -> None:
        assert not d.app.chats
        await d.chat.enter("How is my book?")
        await d.until("It is fine.")
        await d.until(lambda: not d.chat.running)

    assert d.screen.lines[1:] == [
        "",
        "> How is my book?",
        "",
        "- Positions: Main book",
        "",
        "It is fine.",
    ]
    assert plain(d.chat.about()) == "How is my book? | Qwen3 14B"
    assert d.app.sent("PUT", "/seen")


def test_the_live_lines_show_the_growing_row_and_what_waits() -> None:
    @desk(Turn([*said("One\nTw")[:1], finished()], asyncio.Event()))
    async def d(d: Desk) -> None:
        await d.chat.enter("Go")
        await d.until("One")
        await d.chat.enter("and the risk?")
        await d.until(lambda: "waits" in plain(d.chat.rows()[-1]))
        rows = [plain(r) for r in d.chat.rows()]
        assert rows[:2] == ["Tw", ""]
        assert rows[-1] == "1 message waits: and the risk?"

    assert len(d.app.sent("POST", "/messages")) == 2


def test_ctrl_c_stops_the_answer_and_hands_back_what_waited() -> None:
    @desk(Turn([*said("Half")[:1], finished()], asyncio.Event()))
    async def d(d: Desk) -> None:
        assert not await d.chat.stop()
        await d.chat.enter("Go")
        await d.until(lambda: d.chat.running)
        await d.chat.enter("second")
        await d.chat.enter("third")
        assert await d.chat.stop()
        assert await d.chat.stop()
        await d.until("Stopped. Nothing changed.")
        await d.until(lambda: d.screen.filled)
        assert d.screen.filled == "second\n\nthird"
        await d.chat.enter("again")
        await d.until("Fine.")

    assert len(d.app.sent("POST", "/stop")) == 1
    assert len(d.app.chats) == 1


def test_a_stop_that_did_not_get_through_can_be_tried_again() -> None:
    @desk(Turn([*said("Half")[:1], finished()], asyncio.Event()))
    async def d(d: Desk) -> None:
        await d.chat.enter("Go")
        await d.until(lambda: d.chat.running)
        path = f"POST /api/assistant/turns/{d.app.chats['cnv_1'].running}/stop"
        d.app.refuse[path] = (503, {"detail": "Stonks is busy."})
        assert await d.chat.stop()
        assert "Stonks is busy." in d.text
        assert not any("Stopping" in plain(row) for row in d.chat.rows())
        del d.app.refuse[path]
        assert await d.chat.stop()
        await d.until("Stopped. Nothing changed.")


def test_a_change_can_be_turned_down_here_and_never_confirmed() -> None:
    @desk(Turn([*said("I can."), CONFIRM]))
    async def d(d: Desk) -> None:
        await d.chat.enter("Make an alert")
        await d.until("Waits for your yes: Price alert")
        for word in ("yes", "confirm", "1"):
            await d.chat.enter(word)
        assert not d.app.sent("POST", "/resume")
        await d.chat.enter("/stop")
        await d.until("You said no.")

    assert f"{BASE}/assistant/cnv_1" in d.text
    [answer] = d.app.sent("POST", "/resume")
    assert answer == {"interruptId": "int_1", "decision": "cancel", "answer": None}


@pytest.mark.parametrize("typed", ["2", "sap.us", "SAP SE ADR"])
def test_a_question_takes_a_number_or_a_name(typed: str) -> None:
    @desk(Turn([*said("Which?"), QUESTION]))
    async def d(d: Desk) -> None:
        await d.chat.enter("Buy SAP?")
        await d.until("Which listing do you mean?")
        await d.chat.enter("7")
        assert "Type a number from 1 to 2" in d.text
        await d.chat.enter(typed)
        await d.until("Fine.")

    [answer] = d.app.sent("POST", "/resume")
    assert answer["answer"] == {"choice": "SAP.US"}


def test_an_old_chat_opens_with_its_last_messages_card_and_queue() -> None:
    async def nothing(d: Desk) -> None: ...

    app = FakeApp()
    chat = app.chat("Risk", hold="card")
    chat.messages = [
        {"id": 1, "role": "user", "content": "How\x1b[2J risky?"},
        {"id": 2, "role": "tool", "content": "raw"},
        {"id": 3, "role": "assistant", "content": "| A | B |\n|---|---|\n| 1 | 2 |"},
    ]
    chat.card = {**CONFIRM["interrupts"][0], "turnId": "trn_1"}
    d = desk(app=app, chat=chat.id)(nothing)
    assert "> How risky?" in d.text
    assert "raw" not in d.text and "| A |" not in d.text
    assert "Waits for your yes: Price alert" in d.text


def test_opening_a_chat_that_answers_shows_the_answer_from_its_start() -> None:
    async def go() -> None:
        gate = asyncio.Event()
        app = FakeApp(Turn([*said("From the start."), finished()], gate))
        chat = app.chat("Risk")
        app.start(chat, "How risky?", "other")
        await asyncio.sleep(0.02)
        d = Desk(app=app)
        async with app.api() as api:
            d.chat = Chat(api, d.screen)
            await d.chat.start(last=True)
            await d.until("From the start.")
            assert d.chat.running
            gate.set()
            await d.until(lambda: not d.chat.running)
            await d.chat.close()
        assert d.text.count("From the start.") == d.text.count("> How risky?") == 1

    asyncio.run(go())


def test_leaving_while_it_answers_says_that_it_goes_on() -> None:
    @desk(Turn([*said("Half")[:1], finished()], asyncio.Event()))
    async def d(d: Desk) -> None:
        await d.chat.enter("Go")
        await d.until(lambda: d.chat.running)
        await d.chat.enter("/quit")
        assert d.screen.left

    assert d.screen.lines[-1].startswith("  The answer goes on in the console: ")
    assert not d.app.sent("POST", "/stop")


def test_every_command_answers() -> None:
    @desk()
    async def d(d: Desk) -> None:
        for one in COMMANDS:
            before = len(d.screen.lines)
            await d.chat.enter(f"/{one.name}")
            assert len(d.screen.lines) > before or d.screen.left, one.name

    assert "/portfolio-review" in d.text


def test_chats_are_listed_searched_and_opened_by_number() -> None:
    app = FakeApp()
    for title in ("Risk of my book", "Dividends"):
        chat = app.chat(title)
        chat.messages = [{"id": 1, "role": "assistant", "content": f"About {title}."}]

    @desk(app=app)
    async def d(d: Desk) -> None:
        await d.chat.enter("/chats")
        assert "  2  Dividends" in d.text
        await d.chat.enter("/search risk")
        await d.chat.enter("/chats 1")
        assert plain(d.chat.about()).startswith("Risk of my book")
        await d.chat.enter("/chats 9")
        assert "No chat found." in d.text
        await d.chat.enter("/new")
        assert d.chat.id is None


def test_the_model_and_the_skill_are_kept_for_the_first_message() -> None:
    @desk()
    async def d(d: Desk) -> None:
        await d.chat.enter("/model gem")
        await d.chat.enter("/portfolio_review How is it?")
        await d.until("Fine.")
        assert plain(d.chat.about()) == "How is it? | Gemma | skill portfolio-review"
        await d.chat.enter("/skills none")
        await d.chat.enter("/model nope")
        assert "No model nope." in d.text
        await d.chat.enter("/new")
        assert plain(d.chat.about()) == "New chat | Qwen3 14B"

    assert d.app.sent("POST", "/conversations") == [{"model": "gemma", "skillId": "sk_1"}]
    assert d.app.sent("PATCH", "cnv_1") == [{"clearSkill": True}]


def test_the_line_below_names_the_portfolio_and_its_real_money() -> None:
    app = FakeApp()
    live = {"id": "pf_1", "name": "Main book", "stamp": "LIVE", "gone": False}
    main = app.chat("Risk", settings={"model": "gemma", "portfolio": live})
    app.chat("Dividends")

    @desk(app=app, chat=main.id)
    async def d(d: Desk) -> None:
        assert plain(d.chat.about()) == "Main book LIVE | Risk | Gemma"
        assert ("live", "LIVE") in d.chat.about()
        # another device picks the paper book and the usual model
        main.settings = {"portfolio": {**live, "name": "Paper book", "stamp": "PAPER"}}
        app.emit(main, custom("conversation", {"model": None}))
        await d.until(lambda: plain(d.chat.about()) == "Paper book PAPER | Risk | Qwen3 14B")
        await d.chat.enter("/chats dividends")
        await d.chat.enter("/chats 1")
        assert plain(d.chat.about()) == "Dividends | Qwen3 14B"


def test_a_wrong_command_is_not_sent_to_the_model() -> None:
    @desk()
    async def d(d: Desk) -> None:
        await d.chat.enter("/modle gemma")

    assert "No command /modle." in d.text
    assert not d.app.chats


def test_a_chat_is_saved_and_no_file_is_overwritten(tmp_path: Path) -> None:
    @desk()
    async def d(d: Desk) -> None:
        await d.chat.enter("/export")
        assert "This chat is still empty." in d.text
        await d.chat.enter("Ανάλυση")
        await d.until("Fine.")
        for name in ("a.md", "a.json", "a.md"):
            await d.chat.enter(f"/export {tmp_path / name}")

    assert (tmp_path / "a.md").read_text(encoding="utf-8") == "# Ανάλυση\n\nred\n"
    assert json.loads((tmp_path / "a.json").read_text(encoding="utf-8")) == {"title": "Ανάλυση"}
    # a long folder name can break the line inside the sentence
    assert "is already there" in " ".join(d.text.split())


def test_a_refusal_keeps_the_chat_open_and_the_words() -> None:
    @desk()
    async def d(d: Desk) -> None:
        d.app.refuse[CREATE] = (503, {"detail": "The assistant is busy."})
        await d.chat.enter("How is it?")
        assert "The assistant is busy." in d.text
        assert d.screen.filled == "How is it?"
        await d.chat.enter("x" * 8001)
        assert "8,001 characters" in d.text
        d.app.refuse.clear()
        await d.chat.enter("How is it?")
        await d.until("Fine.")


def test_what_was_picked_outlives_a_refused_first_message() -> None:
    @desk()
    async def d(d: Desk) -> None:
        path = "POST /api/assistant/conversations/cnv_1/messages"
        d.app.refuse[path] = (503, {"detail": "The assistant is busy."})
        await d.chat.enter("/model gemma")
        await d.chat.enter("How is it?")
        assert d.app.chats == {}
        await d.chat.enter("How is it?")
        await d.until("Fine.")

    assert d.app.sent("POST", "/conversations") == [{"model": "gemma"}] * 2


def test_an_empty_line_sends_what_a_stop_held() -> None:
    @desk()
    async def d(d: Desk) -> None:
        await d.chat.enter("first")
        await d.until("Fine.")
        chat = d.app.chats["cnv_1"]
        chat.hold = "error"
        await d.chat.enter("held")
        await d.until(lambda: any("Enter sends" in plain(r) for r in d.chat.rows()))
        await d.chat.enter("")
        await d.until("> held")


def test_a_chat_deleted_elsewhere_or_away_for_long_goes_on() -> None:
    @desk(model="gemma")
    async def d(d: Desk) -> None:
        await d.chat.enter("first")
        await d.until("Fine.")
        chat = d.app.chats["cnv_1"]
        d.app.emit(chat, custom("reset", {"reason": "buffer_expired"}))
        await d.until(lambda: d.text.count("> first") == 2)
        d.app.emit(chat, custom("reset", {"reason": "deleted"}))
        await d.until("This chat was deleted.")
        assert d.chat.id is None
        assert plain(d.chat.about()) == "New chat | Qwen3 14B"


def test_a_card_answered_in_the_console_is_gone_here() -> None:
    @desk(Turn([*said("Which?"), QUESTION]))
    async def d(d: Desk) -> None:
        await d.chat.enter("Buy SAP?")
        await d.until("Which listing do you mean?")
        chat = d.app.chats["cnv_1"]
        chat.hold = None
        d.app.emit(chat, custom("queue", {"items": [], "hold": None}))
        await asyncio.sleep(0.05)
        await d.chat.enter("1")
        await d.until("Fine.")

    assert d.app.sent("POST", "/messages")[-1]["text"] == "1"


def test_a_lost_connection_is_said_until_it_is_back() -> None:
    @desk(Turn([*said("One"), finished()]))
    async def d(d: Desk) -> None:
        path = "GET /api/assistant/conversations/cnv_1/events"
        d.app.refuse[path] = httpx2.ConnectError("gone")
        await d.chat.enter("Go")
        await d.until(lambda: "Connection lost" in plain(d.chat.rows()[-1]))
        del d.app.refuse[path]
        await d.until("One")
        assert d.chat.rows() == [[]]


def test_a_refused_stream_opens_the_chat_again_with_the_next_message() -> None:
    @desk()
    async def d(d: Desk) -> None:
        path = "GET /api/assistant/conversations/cnv_1/events"
        d.app.refuse[path] = (403, {"detail": "Not now."})
        await d.chat.enter("one")
        await d.until("Not now.")
        await d.until(lambda: not d.chat.running)
        d.app.refuse.clear()
        await d.chat.enter("two")
        await d.until("> two")
        await d.until(lambda: d.text.count("Fine.") == 2)


def test_an_assistant_that_is_off_ends_the_command() -> None:
    app = FakeApp()
    app.refuse["GET /api/assistant/status"] = (200, {"configured": False})

    async def nothing(d: Desk) -> None: ...

    with pytest.raises(ApiError, match="no model server"):
        desk(app=app)(nothing)
