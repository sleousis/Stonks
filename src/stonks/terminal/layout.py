"""Lines of styled text, measured in terminal cells.

A :data:`Line` is a list of ``(role, text)``. A role says what the text is,
and :mod:`screen` and :mod:`prompt` say how it looks. No role carries a
meaning that the words do not: with no color the lines read the same.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Literal

#: ``strong`` headings and names, ``code`` tickers and commands, ``dim``
#: what only supports the answer, ``accent`` you or the assistant acting,
#: ``live`` real money (the only use of that color), ``bad`` a failure.
Role = Literal["", "strong", "code", "dim", "accent", "live", "bad"]
Span = tuple[Role, str]
Line = list[Span]

_TAB = "    "


def cells(text: str) -> int:
    """How many columns the terminal draws ``text`` in."""
    from rich.cells import cell_len

    return cell_len(text)


def plain(line: Iterable[Span]) -> str:
    return "".join(text for _, text in line)


def pad(text: str, width: int, *, right: bool = False) -> str:
    """``text`` filled with spaces to ``width`` cells."""
    gap = " " * max(0, width - cells(text))
    return gap + text if right else text + gap


def cut(text: str, width: int) -> str:
    """``text`` cut to ``width`` cells, with a sign that it was."""
    if cells(text) <= width:
        return text
    out, used = "", 0
    for ch in text:
        size = cells(ch)
        if used + size > width - 1:
            break
        out, used = out + ch, used + size
    return out.rstrip() + "…"


def cut_line(line: Line, width: int) -> Line:
    """:func:`cut` for a line, which keeps its styles."""
    whole = plain(line)
    short = cut(whole, width)
    if short == whole:
        return line
    out: Line = []
    left = len(short) - 1
    for role, text in line:
        kept = text[:left]
        left -= len(kept)
        add(out, role, kept)
    add(out, out[-1][0] if out else "", short[-1])
    return out


def add(line: Line, role: Role, text: str) -> None:
    """Append ``text``, joined to the last span when the role is the same."""
    if not text:
        return
    if line and line[-1][0] == role:
        line[-1] = (role, line[-1][1] + text)
    else:
        line.append((role, text))


class Wrapper:
    """Breaks one paragraph into rows as it arrives. A row that came out
    never changes, however the rest continues."""

    def __init__(self, width: int, *, first: Line | None = None, indent: str = "") -> None:
        self._width = max(8, width)
        self._indent = indent
        self._prefix: Line = list(first or [])
        self._row: list[tuple[Role, str, int]] = []
        self._used = 0
        self._room = self._width - cells(plain(self._prefix))

    def add(self, spans: Iterable[Span]) -> list[Line]:
        done: list[Line] = []
        for role, text in spans:
            for ch in text.replace("\t", _TAB):
                size = cells(ch)
                self._row.append((role, ch, size))
                self._used += size
                while self._used > self._room and ch != " " and size:
                    done.append(self._break())
        return done

    def _break(self) -> Line:
        at = max((i for i, (_, ch, _) in enumerate(self._row) if ch == " "), default=0)
        if at:
            head, rest = self._row[:at], self._row[at + 1 :]
        else:
            fits, used = 0, 0
            for _, _, size in self._row:
                used += size
                if used > self._room:
                    break
                fits += 1
            head, rest = self._row[: max(1, fits)], self._row[max(1, fits) :]
        out = self._line(head)
        self._prefix = [("", self._indent)] if self._indent else []
        self._room = max(2, self._width - cells(self._indent))  # one wide letter
        self._row = rest
        self._used = sum(size for _, _, size in rest)
        return out

    def _line(self, row: Sequence[tuple[Role, str, int]]) -> Line:
        end = len(row)
        while end and row[end - 1][1] == " ":
            end -= 1
        line: Line = list(self._prefix)
        for role, ch, _ in row[:end]:
            add(line, role, ch)
        return line

    def tail(self) -> Line:
        """The row that is not full yet."""
        return self._line(self._row)


def wrap(
    line: Iterable[Span], width: int, *, first: Line | None = None, indent: str = ""
) -> list[Line]:
    """``line`` in rows of at most ``width`` cells. ``first`` starts the
    first row and ``indent`` every other one."""
    wrapper = Wrapper(width, first=first, indent=indent)
    rows = wrapper.add(line)
    return [*rows, wrapper.tail()]
