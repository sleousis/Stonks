"""The seam to the terminal, and the plain side of it.

A :class:`Pane` takes finished lines and one live line. :class:`PlainPane`
writes to a file or a pipe: no codes, no live line, no wrapping.
:mod:`stonks.terminal.prompt` has the one for a real terminal. Reading a
question from a pipe and writing Greek to one live here too.
"""

from __future__ import annotations

import codecs
import io
import locale
import sys
import time
from collections.abc import Callable
from typing import BinaryIO, Protocol, TextIO

from stonks.terminal.layout import Line, cut, plain

_NO_WRAP = 10_000


class NoTerminal(Exception):
    """There is no terminal to draw in."""


class Pane(Protocol):
    @property
    def live(self) -> bool:
        """Whether a person watches: there is a live line to move."""
        ...

    def width(self) -> int: ...

    def write(self, lines: list[Line]) -> None:
        """Add finished lines."""
        ...

    def show(self, line: Line) -> None:
        """Put ``line`` under them, in place of the live line before."""
        ...


class PlainPane:
    live = False

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    def width(self) -> int:
        return _NO_WRAP

    def write(self, lines: list[Line]) -> None:
        self._stream.write("".join(f"{plain(line).rstrip()}\n" for line in lines))
        self._stream.flush()

    def show(self, line: Line) -> None:
        """No live line here."""


class Progress:
    """What runs now and for how long, as the live line."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._words = ""
        self._since = 0.0

    def set(self, words: str | None) -> None:
        if (words or "") != self._words:
            self._words, self._since = words or "", self._clock()

    def line(self, width: int) -> Line:
        if not self._words:
            return []
        passed = int(self._clock() - self._since)
        time_so_far = f", {passed} s" if passed >= 2 else ""
        return [("accent", cut(self._words, max(8, width - len(time_so_far))) + time_so_far)]


# ---- pipes ------------------------------------------------------------------------------


def is_terminal(stream: TextIO | None) -> bool:
    try:
        return stream is not None and stream.isatty()
    except ValueError:  # already closed
        return False


def use_utf8(*streams: TextIO | None) -> None:
    """Write UTF-8 to pipes and files. Windows would pick an old code page
    that has no Greek beside other scripts, and fail on the first letter."""
    for stream in streams:
        if isinstance(stream, io.TextIOWrapper) and not is_terminal(stream):
            stream.reconfigure(encoding="utf-8", errors="replace")


def read_pipe(stream: BinaryIO) -> str:
    """The whole of a pipe as text, whichever program wrote it."""
    data = stream.read()
    for mark, name in (
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ):
        if data.startswith(mark):
            return data.decode(name, errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(_console_encoding(), errors="replace")


def _console_encoding() -> str:
    """The code page ``cmd`` writes a pipe in, ``cp737`` or ``cp1253`` on a
    Greek Windows."""
    if sys.platform == "win32":
        import ctypes

        page = ctypes.windll.kernel32.GetConsoleOutputCP()
        name = f"cp{page or ctypes.windll.kernel32.GetOEMCP()}"
    else:
        name = locale.getencoding()
    try:
        return codecs.lookup(name).name
    except LookupError:
        return "utf-8"
