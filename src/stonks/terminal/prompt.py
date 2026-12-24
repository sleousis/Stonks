"""A real terminal: the only module that knows ``prompt_toolkit``.

It picks the Windows console, Windows Terminal or a Unix terminal by
itself and honors ``NO_COLOR``. The colors are the terminal's own sixteen,
so they follow the reader's light or dark theme.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
import time
from collections.abc import Callable, Coroutine, Iterable
from typing import Any

from prompt_toolkit import PromptSession, print_formatted_text
from prompt_toolkit.application import in_terminal
from prompt_toolkit.completion import CompleteEvent, Completer, Completion
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.input import Input
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
from prompt_toolkit.output import Output, create_output
from prompt_toolkit.output.vt100 import Vt100_Output
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import is_dumb_terminal

from stonks.terminal.chat import Chat
from stonks.terminal.layout import Line, Role, cells, cut, plain
from stonks.terminal.screen import NoTerminal

#: Longer rows are hard to read, however wide the window is.
MAX_WIDTH = 100
#: Two presses of Ctrl+C within this time leave an idle chat.
_TWICE = 2.0

#: Yellow stands for real money and nothing else (DESIGN.md, the brass rule).
_ROLES: dict[Role, str] = {
    "": "",
    "strong": "class:strong",
    "code": "class:code",
    "dim": "class:dim",
    "accent": "class:accent",
    "live": "class:live",
    "bad": "class:bad",
}
_STYLE = Style.from_dict(
    {
        "strong": "bold",
        "code": "",
        "dim": "ansibrightblack",
        "accent": "ansibrightblue",
        "live": "bold ansiyellow",
        "bad": "ansibrightred",
        "bottom-toolbar": "noreverse ansibrightblack",
        "completion-menu": "bg:default fg:default",
        "completion-menu.completion": "bg:default fg:default",
        "completion-menu.completion.current": "reverse",
        "completion-menu.meta.completion": "bg:default fg:ansibrightblack",
        "completion-menu.meta.completion.current": "bg:default fg:default",
        "scrollbar.background": "bg:default",
        "scrollbar.button": "reverse",
    }
)


def _console_errors() -> tuple[type[Exception], ...]:
    if sys.platform == "win32":
        from prompt_toolkit.output.win32 import NoConsoleScreenBufferError

        return (NoConsoleScreenBufferError, OSError)
    return (OSError,)


def open_output() -> Output:
    """The terminal on stdout, or :class:`NoTerminal` when it cannot be
    drawn in."""
    if is_dumb_terminal():
        raise NoTerminal
    try:
        output = create_output(stdout=sys.stdout)
        output.get_size()
    except _console_errors() as error:
        raise NoTerminal from error
    return output


def draws_blocks(output: Output) -> bool:
    """Whether chart blocks can be drawn. The font of the old Windows
    console has none, and an old locale cannot write them."""
    if sys.platform == "win32":
        from prompt_toolkit.output.win32 import Win32Output

        return not isinstance(output, Win32Output)
    return isinstance(output, Vt100_Output) and "utf" in output.encoding().lower()


def _fragments(line: Line) -> list[tuple[str, str]]:
    return [(_ROLES[role], text) for role, text in line]


def _print(output: Output, lines: Iterable[Line]) -> None:
    rows: list[tuple[str, str]] = []
    for line in lines:
        rows += [*_fragments(line), ("", "\n")]
    print_formatted_text(
        FormattedText(rows),
        end="",
        output=output,
        style=_STYLE,
        color_depth=output.get_default_color_depth(),
        include_default_pygments_style=False,
    )


def _width(output: Output) -> int:
    return max(20, min(MAX_WIDTH, output.get_size().columns - 1))


class TtyPane:
    """Finished lines that scroll, and one live line under them."""

    live = True

    def __init__(self, output: Output) -> None:
        self._output = output
        self._line: Line = []

    def width(self) -> int:
        return _width(self._output)

    def _clear(self) -> None:
        if self._line:
            self._output.cursor_backward(cells(plain(self._line)))
            self._output.erase_end_of_line()
            self._output.flush()
            self._line = []

    def write(self, lines: list[Line]) -> None:
        live = self._line
        self._clear()
        _print(self._output, lines)
        self.show(live)

    def show(self, line: Line) -> None:
        if line == self._line:
            return
        self._clear()
        if line:
            print_formatted_text(
                FormattedText(_fragments(line)),
                end="",
                output=self._output,
                style=_STYLE,
                color_depth=self._output.get_default_color_depth(),
                include_default_pygments_style=False,
            )
        self._line = line


class _Commands(Completer):
    def __init__(self, chat: Chat) -> None:
        self._chat = chat

    def get_completions(
        self, document: Document, complete_event: CompleteEvent
    ) -> Iterable[Completion]:
        for new, about, old in self._chat.offers.matches(document.text_before_cursor):
            yield Completion(new, start_position=-len(old), display_meta=cut(about, 60))


class ChatPrompt:
    """The line you type in, with the answer growing above it."""

    def __init__(self, *, output: Output | None = None, input: Input | None = None) -> None:
        self._output = output or open_output()
        self._input = input
        self._waiting: list[Line] = []
        self._writer: asyncio.Task[None] | None = None
        self._typed: asyncio.Queue[str] = asyncio.Queue()
        self._tasks: set[asyncio.Task[None]] = set()
        self._pressed = -_TWICE
        self._session: PromptSession[str] | None = None
        self._chat: Chat | None = None

    @property
    def blocks(self) -> bool:
        return draws_blocks(self._output)

    # ---- the chat's side (ChatScreen) ---------------------------------------------------

    def width(self) -> int:
        return _width(self._output)

    def write(self, lines: list[Line]) -> None:
        self._waiting += lines
        if self._writer is None or self._writer.done():
            self._writer = asyncio.ensure_future(self._flush())

    async def _flush(self) -> None:
        while self._waiting:
            async with in_terminal():
                lines, self._waiting = self._waiting, []
                _print(self._output, lines)

    async def written(self) -> None:
        """Return when every line given to :meth:`write` is on the screen."""
        if self._writer is not None:
            await self._writer

    def refresh(self) -> None:
        if self._session is not None:
            self._session.app.invalidate()

    def fill(self, text: str) -> None:
        if self._session is not None:
            buffer = self._session.default_buffer
            words = "\n".join(filter(None, [text, buffer.text]))
            buffer.document = Document(words, len(words))

    def leave(self) -> None:
        if self._session is not None and self._session.app.is_running:
            self._session.app.exit(result="")

    # ---- typing -------------------------------------------------------------------------

    async def run(self, chat: Chat, before: Iterable[str]) -> None:
        """Take lines until the person leaves. ``before`` is what they asked
        before, oldest first, for the Up key. It is kept in memory only."""
        self._chat = chat
        await self.written()
        slash = Condition(lambda: session.default_buffer.text.startswith("/"))
        session: PromptSession[str] = PromptSession(
            message=self._message,
            multiline=True,
            prompt_continuation="  ",
            completer=_Commands(chat),
            complete_while_typing=slash,
            history=InMemoryHistory(list(before)),
            key_bindings=self._keys(),
            bottom_toolbar=self.status,
            style=_STYLE,
            include_default_pygments_style=False,
            erase_when_done=True,
            input=self._input,
            output=self._output,
        )
        self._session = session
        self._go(self._work(chat))
        self._go(self._tick(chat))
        try:
            with contextlib.suppress(EOFError):
                await session.prompt_async()
        finally:
            for task in list(self._tasks):
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)

    def _go(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._over)

    def _over(self, task: asyncio.Task[None]) -> None:
        """An error nobody expected ends the chat. A prompt that no longer
        does anything would be worse."""
        self._tasks.discard(task)
        if task.cancelled() or (error := task.exception()) is None:
            return
        if self._session is not None and self._session.app.is_running:
            self._session.app.exit(exception=error)

    async def _work(self, chat: Chat) -> None:
        """One typed line after the other, in the order they were typed."""
        while True:
            await chat.enter(await self._typed.get())

    async def _tick(self, chat: Chat) -> None:
        """Move the seconds while an answer runs."""
        while True:
            await asyncio.sleep(1)
            if chat.running:
                self.refresh()

    def _message(self) -> FormattedText:
        rows: list[tuple[str, str]] = []
        if self._chat is not None:
            for line in self._chat.rows():
                rows += [*_fragments(line), ("", "\n")]
        return FormattedText([*rows, ("class:accent", "> ")])

    def status(self) -> str:
        """The line under the prompt."""
        if time.monotonic() - self._pressed < _TWICE:
            return "Press Ctrl+C again to leave"
        return cut(self._chat.about(), self.width()) if self._chat is not None else ""

    def _keys(self) -> KeyBindings:
        keys = KeyBindings()

        @keys.add("enter")
        def send(event: KeyPressEvent) -> None:
            buffer = event.current_buffer
            text = buffer.text
            buffer.reset(append_to_history=bool(text.strip()))
            self._typed.put_nowait(text)

        @keys.add("escape", "enter")
        def new_line(event: KeyPressEvent) -> None:
            event.current_buffer.insert_text("\n")

        @keys.add("c-c")
        @keys.add("<sigint>")
        def interrupt(event: KeyPressEvent) -> None:
            chat, buffer, now = self._chat, event.current_buffer, time.monotonic()
            if chat is not None and chat.running:
                self._go(_ignore(chat.stop))
            elif buffer.text:
                buffer.reset()
            elif now - self._pressed < _TWICE:
                self.leave()
            else:
                self._pressed = now
                asyncio.get_running_loop().call_later(_TWICE, self.refresh)

        @keys.add("c-d", filter=Condition(lambda: not self._text()))
        def leave(event: KeyPressEvent) -> None:
            self.leave()

        return keys

    def _text(self) -> str:
        return self._session.default_buffer.text if self._session is not None else ""


async def _ignore(work: Callable[[], Coroutine[Any, Any, bool]]) -> None:
    await work()
