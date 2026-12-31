"""The real terminal side, on a pipe instead of a screen (REQ-API-CLI-19,
REQ-API-CLI-24)."""

from __future__ import annotations

import asyncio
import io
import re
from collections.abc import Awaitable, Callable

import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import PipeInput, create_pipe_input
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.output.vt100 import Vt100_Output

from stonks.terminal.chat import Chat
from stonks.terminal.layout import plain
from stonks.terminal.prompt import MAX_WIDTH, ChatPrompt, TtyPane
from tests.unit.terminal.fake_app import FakeApp, Turn, finished, said, until

_CODES = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b[()][A-Z0-9]|\x1b[=>78]")


def _output(out: io.StringIO, columns: int = 60, depth: ColorDepth | None = None) -> Vt100_Output:
    return Vt100_Output(
        out, lambda: Size(rows=24, columns=columns), term="xterm", default_color_depth=depth
    )


class Seat:
    def __init__(self, app: FakeApp, keys: PipeInput) -> None:
        self.app, self.keys, self.out = app, keys, io.StringIO()
        self.prompt = ChatPrompt(output=_output(self.out), input=keys)
        self.chat: Chat = None  # type: ignore[assignment]

    @property
    def seen(self) -> str:
        return _CODES.sub("", self.out.getvalue())

    async def until(self, found: str | Callable[[], object]) -> None:
        there = (lambda: found in self.seen) if isinstance(found, str) else found
        await until(there, lambda: self.seen)


def sit(app: FakeApp, work: Callable[[Seat], Awaitable[None]]) -> Seat:
    """Run ``stonks chat`` and type into it. It must end by itself."""

    async def go() -> Seat:
        with create_pipe_input() as keys:
            seat = Seat(app, keys)
            async with app.api() as api:
                seat.chat = Chat(api, seat.prompt)
                await seat.chat.start()
                typing = asyncio.ensure_future(work(seat))
                await asyncio.wait_for(seat.prompt.run(seat.chat, ["asked before"]), 20)
                await typing
                await seat.chat.close()
                await seat.prompt.written()
            return seat

    return asyncio.run(go())


def test_a_line_is_sent_and_the_answer_stands_above_the_prompt() -> None:
    async def work(seat: Seat) -> None:
        await seat.until("/help lists")
        seat.keys.send_text("Πώς πάει;\r")
        await seat.until("Fine.")
        await seat.until(lambda: not seat.chat.running)
        seat.keys.send_text("\x04")

    seat = sit(FakeApp(), work)
    assert seat.app.sent("POST", "/messages")[0]["text"] == "Πώς πάει;"


def test_alt_enter_adds_a_line_and_up_brings_back_what_was_asked() -> None:
    async def work(seat: Seat) -> None:
        await seat.until("> ")
        seat.keys.send_text("\x1b[A\x1b\rmore\r")
        await seat.until("Fine.")
        seat.keys.send_text("/quit\r")

    seat = sit(FakeApp(), work)
    assert seat.app.sent("POST", "/messages")[0]["text"] == "asked before\nmore"


def test_ctrl_c_stops_an_answer_then_clears_then_leaves() -> None:
    async def work(seat: Seat) -> None:
        seat.keys.send_text("Go\r")
        await seat.until(lambda: seat.chat.running)
        seat.keys.send_text("typing")
        seat.keys.send_text("\x03")
        await seat.until("Stopped. Nothing changed.")
        await seat.until(lambda: not seat.chat.running)
        seat.keys.send_text("\x03")
        await asyncio.sleep(0.05)
        seat.keys.send_text("\x03")
        await seat.until(lambda: plain(seat.prompt.status()) == "Press Ctrl+C again to leave")
        seat.keys.send_text("\x03")

    seat = sit(FakeApp(Turn([*said("Half")[:1], finished()], asyncio.Event())), work)
    assert len(seat.app.sent("POST", "/stop")) == 1
    assert len(seat.app.sent("POST", "/messages")) == 1


def test_a_slash_offers_the_commands_and_the_skills() -> None:
    async def work(seat: Seat) -> None:
        await seat.until("> ")
        seat.keys.send_text("/")
        await seat.until("Start a new chat")
        seat.keys.send_text("portf")
        await seat.until("Look at one book")
        seat.keys.send_text("\x03\x04")

    sit(FakeApp(), work)


def test_an_error_nobody_expected_ends_the_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(_: Chat, text: str) -> None:
        raise RuntimeError(text)

    async def work(seat: Seat) -> None:
        seat.keys.send_text("boom\r")

    monkeypatch.setattr(Chat, "enter", broken)
    with pytest.raises(RuntimeError, match="boom"):
        sit(FakeApp(), work)


def test_an_answer_that_breaks_the_reader_ends_the_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: object, **__: object) -> None:
        raise RuntimeError("odd event")

    async def work(seat: Seat) -> None:
        monkeypatch.setattr("stonks.terminal.transcript.Transcript.show", broken)
        seat.keys.send_text("Go\r")

    with pytest.raises(RuntimeError, match="odd event"):
        sit(FakeApp(), work)


def _pane(depth: ColorDepth | None = None, columns: int = 40) -> tuple[TtyPane, io.StringIO]:
    out = io.StringIO()
    return TtyPane(_output(out, columns, depth)), out


def test_the_live_line_is_replaced_and_not_repeated() -> None:
    pane, out = _pane()
    pane.show([("accent", "Reading")])
    size = len(out.getvalue())
    pane.show([("accent", "Reading")])
    assert len(out.getvalue()) == size
    pane.write([[("", "Αξία")]])
    pane.show([])
    text = out.getvalue()
    assert "\x1b[7D" in text and "\x1b[K" in text
    assert "Αξία" in text


def test_no_color_leaves_no_color() -> None:
    pane, out = _pane(ColorDepth.DEPTH_1_BIT)
    pane.write([[("live", "LIVE"), ("bad", "x"), ("accent", "y"), ("dim", "z")]])
    assert not re.search(r"\x1b\[[0-9;]*(3[0-9]|9[0-9])[;m]", out.getvalue())
    pane, out = _pane(ColorDepth.DEPTH_4_BIT)
    pane.write([[("live", "LIVE")]])
    assert re.search(r"\x1b\[[0-9;]*33", out.getvalue())


@pytest.mark.parametrize(("columns", "width"), [(10, 20), (40, 39), (300, MAX_WIDTH)])
def test_a_page_is_never_wider_than_it_reads(columns: int, width: int) -> None:
    assert _pane(columns=columns)[0].width() == width
