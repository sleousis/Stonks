"""Markdown as lines of styled text, while it is still being written.

:class:`Markdown` takes the answer in pieces. Each row comes out once, when
nothing that follows can change it, and :meth:`Markdown.tail` is the row
that is still growing. Small on purpose: headings, lists, quotes, tables,
code blocks, bold, code and links. What it does not know stays as written.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from stonks.terminal.layout import Line, Role, Span, Wrapper, add, cells, pad, plain, wrap

_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^#{1,6}\s+")
_ITEM = re.compile(r"^(\s*)([-*+]|\d{1,3}[.)])\s+")
_QUOTE = re.compile(r"^>\s?")
_RULE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
_DIVIDER = re.compile(r"^:?-+:?$")
_LINK = re.compile(r"\[([^\]\n]*)\]\(([^)\s]*)\)")
_NUMBER = re.compile(r"^[+\-\N{MINUS SIGN}]?[$€£]?\d[\d.,\s]*\s?(%|[A-Z]{3}|[$€£])?$")
#: How a line may start that is not a plain paragraph. While only this much
#: of it is there, nothing is known about the line yet.
_MAYBE_BLOCK = re.compile(r"^\s*([-*+>#|`~_]{0,6}|\d{1,3}[.)]?)\s*$")
_MARKS = "*`["
#: An opening mark that finds no partner in this many characters is text.
_MAX_MARK = 400


class _Inline:
    """The styles inside one line. ``feed`` returns only what is certain."""

    def __init__(self, base: str, role: Role = "") -> None:
        self._base = base
        self._role: Role = role
        self._bold = False
        self._raw = ""
        self._before = " "

    def feed(self, text: str) -> Line:
        self._raw += text
        return self._take(final=False)

    def finish(self) -> Line:
        return self._take(final=True)

    def rest(self) -> Line:
        """What is held back, as it would look if the line ended now."""
        other = _Inline(self._base, self._role)
        other._bold, other._raw, other._before = self._bold, self._raw, self._before
        return other.finish()

    def _style(self) -> Role:
        return "strong" if self._bold else self._role

    def _take(self, *, final: bool) -> Line:
        out: Line = []
        while self._raw:
            step = self._step(final)
            if step is None:
                break
            for role, text in step:
                add(out, role, text)
                self._before = text[-1:] or self._before
        return out

    def _step(self, final: bool) -> Line | None:
        """One piece from the front, or ``None`` when more text decides it."""
        raw = self._raw
        at = next((i for i, ch in enumerate(raw) if ch in _MARKS or ch == "\\"), len(raw))
        if at:
            self._raw = raw[at:]
            return [(self._style(), raw[:at])]
        if raw[0] == "\\":
            if len(raw) == 1 and not final:
                return None
            keep = raw[1:2] if raw[1:2] in tuple("\\`*_[]()#|-.!~<>") else raw[:2]
            self._raw = raw[2:]
            return [(self._style(), keep or "\\")]
        if raw[0] == "`":
            return self._code(final)
        if raw[0] == "[":
            return self._link(final)
        return self._star(final)

    def _literal(self, size: int) -> Line:
        text, self._raw = self._raw[:size], self._raw[size:]
        return [(self._style(), text)]

    def _waits(self, final: bool) -> bool:
        return not final and len(self._raw) < _MAX_MARK

    def _code(self, final: bool) -> Line | None:
        end = self._raw.find("`", 1)
        if end < 0:
            if self._waits(final):
                return None
            text, self._raw = (self._raw[1:], "") if final else (self._raw[:1], self._raw[1:])
            return [("code" if final else self._style(), text)]
        text, self._raw = self._raw[1:end], self._raw[end + 1 :]
        return [("code", text)] if text else []

    def _link(self, final: bool) -> Line | None:
        match = _LINK.match(self._raw)
        if match is None:
            closed = self._raw.find("]")
            open_ended = (
                closed < 0
                or closed == len(self._raw) - 1
                or (self._raw[closed + 1] == "(" and ")" not in self._raw[closed:])
            )
            return None if open_ended and self._waits(final) else self._literal(1)
        self._raw = self._raw[match.end() :]
        label, url = match[1].replace("**", "").replace("`", ""), match[2]
        address = self._base + url if url.startswith("/") else url
        if not label or not address or address == label:
            return [("accent", address) if not label else (self._style(), label)]
        return [(self._style(), label), ("", " ("), ("accent", address), ("", ")")]

    def _star(self, final: bool) -> Line | None:
        raw = self._raw
        run = len(raw) - len(raw.lstrip("*"))
        if run == len(raw) and not final:
            return None
        after = raw[run : run + 1] or " "
        if run >= 2 and (self._bold or not after.isspace()):
            self._raw = raw[run:]
            self._bold = not self._bold
            return []
        if run == 1 and not after.isspace() and not self._before.isalnum():
            end = raw.find("*", 1)
            if end > 1 and not raw[end - 1].isspace():
                self._raw = raw[1:end] + raw[end + 1 :]
                return []
            if end < 0 and self._waits(final):
                return None
        return self._literal(run)


class Markdown:
    def __init__(self, width: Callable[[], int], *, base: str = "") -> None:
        self._width = width
        self._base = base.rstrip("/")
        self._line = ""  # the raw line, until its block is known
        self._wrapper: Wrapper | None = None
        self._inline: _Inline | None = None
        self._in_code = False
        self._table: list[str] = []
        self._written = False
        self._gap = False

    # ---- in ---------------------------------------------------------------------------

    def feed(self, text: str) -> list[Line]:
        out: list[Line] = []
        for i, part in enumerate(text.split("\n")):
            if i:
                out += self._end_line()
            if part:
                out += self._more(part)
        return out

    def finish(self) -> list[Line]:
        """The end of the answer: everything that was held back."""
        out: list[Line] = []
        if self._line or self._wrapper:
            out += self._end_line()
        out += self._close_table()
        self._gap = self._in_code = False
        return out

    def tail(self) -> Line:
        """The line that is still growing, for the live row."""
        if self._wrapper is not None and self._inline is not None:
            tail = self._wrapper.tail()
            for role, text in self._inline.rest():
                add(tail, role, text)
            return tail
        if self._table:
            rows = max(0, len(self._table) - 2)
            if rows:
                return [("dim", f"Table, {rows} {'row' if rows == 1 else 'rows'} so far")]
            return [("dim", "Table")]
        return [("", self._line)] if self._in_code and self._line else []

    # ---- one line ---------------------------------------------------------------------

    def _more(self, part: str) -> list[Line]:
        if self._inline is not None and self._wrapper is not None:
            return self._wrapper.add(self._inline.feed(part))
        self._line += part
        if self._in_code or _FENCE.match(self._line) or self._line.lstrip().startswith("|"):
            return []  # code and tables are laid out when the line is whole
        if _MAYBE_BLOCK.match(self._line) or not self._line.strip():
            return []
        return self._start_paragraph()

    def _start_paragraph(self) -> list[Line]:
        """The block of the line is known: the rest streams through it."""
        text, self._line = self._line, ""
        first: Line = []
        indent, role = "", ""
        if heading := _HEADING.match(text):
            text, role = text[heading.end() :], "strong"
        elif item := _ITEM.match(text):
            deep = " " * min(len(item[1].expandtabs(4)), 8)
            mark = "-" if item[2] in "-*+" else item[2]
            first = [("", f"{deep}{mark} ")]
            indent = deep + " " * (len(mark) + 1)
            text = text[item.end() :]
        elif quote := _QUOTE.match(text):
            first = [("dim", "| ")]
            indent, role = "| ", "dim"
            text = text[quote.end() :]
        out = self._before_block(tight=bool(first))
        self._wrapper = Wrapper(self._width(), first=first, indent=indent)
        self._inline = _Inline(self._base, "strong" if role == "strong" else "")
        return out + self._wrapper.add(self._inline.feed(text))

    def _end_line(self) -> list[Line]:
        if self._wrapper is None and self._line and not self._whole_line():
            out = self._start_paragraph()
        else:
            out = []
        if self._wrapper is not None and self._inline is not None:
            out += self._wrapper.add(self._inline.finish())
            tail = self._wrapper.tail()
            self._wrapper = self._inline = None
            self._written = True
            return [*out, tail] if tail else out
        text, self._line = self._line, ""
        if _FENCE.match(text):
            out = self._close_table()
            self._in_code = not self._in_code
            return out + (self._before_block() if self._in_code else [])
        if self._in_code:
            self._written = True
            return wrap([("", text)], self._width(), first=[("", "  ")], indent="  ")
        if text.lstrip().startswith("|"):
            self._table.append(text.strip())
            return []
        out = self._close_table()
        self._gap = True  # a blank line or a rule: one empty row before the next block
        return out

    def _whole_line(self) -> bool:
        """Lines that are laid out at once and not word by word."""
        text = self._line
        return bool(
            self._in_code
            or _FENCE.match(text)
            or text.lstrip().startswith("|")
            or not text.strip()
            or _RULE.match(text)
        )

    def _before_block(self, *, tight: bool = False) -> list[Line]:
        out = self._close_table()
        if self._gap and self._written:
            out.append([])
        self._gap = False
        return out

    # ---- tables -----------------------------------------------------------------------

    def _close_table(self) -> list[Line]:
        if not self._table:
            return []
        raw, self._table = self._table, []
        rows = [[_cell(c, self._base) for c in _split(line)] for line in raw]
        if len(raw) > 1 and all(_DIVIDER.match(c.strip()) for c in _split(raw[1])):
            head, body = rows[0], rows[2:]
        else:
            head, body = [], rows
        out: list[Line] = [[]] if self._gap and self._written else []
        self._gap, self._written = False, True
        return out + table(head, body, self._width())


def _split(line: str) -> list[str]:
    inner = line.strip().removeprefix("|")
    if inner.endswith("|") and not inner.endswith("\\|"):
        inner = inner[:-1]
    return [c.replace("\\|", "|").strip() for c in re.split(r"(?<!\\)\|", inner)]


def _cell(text: str, base: str) -> str:
    inline = _Inline(base)
    return plain([*inline.feed(text), *inline.finish()])


def table(head: list[str], body: list[list[str]], width: int) -> list[Line]:
    """Rows in columns, numbers to the right. Too wide for the terminal, each
    row becomes a short list of ``name: value`` instead."""
    count = max([len(head), *(len(r) for r in body)], default=0)
    if not count:
        return []
    head = head + [""] * (count - len(head)) if head else []
    body = [r + [""] * (count - len(r)) for r in body]
    every = [head, *body] if head else body
    sizes = [max(cells(r[i]) for r in every) for i in range(count)]
    if sum(sizes) + 2 * (count - 1) > width:
        return _stacked(head, body, width)
    right = [
        any(r[i] for r in body) and all(not r[i] or _NUMBER.match(r[i]) for r in body)
        for i in range(count)
    ]

    def row(values: list[str], role: Role) -> Line:
        text = "  ".join(pad(v, sizes[i], right=right[i]) for i, v in enumerate(values))
        return [(role, text.rstrip())]

    out: list[Line] = []
    if head:
        out.append(row(head, "strong"))
        out.append([("dim", "  ".join("-" * n for n in sizes))])
    return out + [row(r, "") for r in body]


def _stacked(head: list[str], body: list[list[str]], width: int) -> list[Line]:
    out: list[Line] = []
    for n, values in enumerate(body):
        if n:
            out.append([])
        for i, value in enumerate(values):
            name: list[Span] = [("dim", f"{head[i]}: ")] if head and head[i] else []
            out += wrap([*name, ("", value)], width, indent="  ")
    return out


def render(text: str, width: int, *, base: str = "") -> list[Line]:
    """A whole text at once."""
    markdown = Markdown(lambda: width, base=base)
    return [*markdown.feed(text), *markdown.finish()]
