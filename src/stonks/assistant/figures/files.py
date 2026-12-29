"""The figures of attached files, as the model read them (CHAT-GRND-1).

A file reaches the model as ``<attachment trust="untrusted" name="...">``
text (:mod:`stonks.assistant.attachments`). A table in it (comma, semicolon,
tab or bar between the cells) becomes rows keyed by its header, so a figure
of a file is tied to its row and column like one of a tool. Anything else is
plain words. A file is what the person gave, never Stonks data, so its
figures name the file and it never dates the answer.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Sequence
from typing import Any

from stonks.assistant.figures.facts import TICKER, ToolData, written_day
from stonks.assistant.figures.measures import key_words
from stonks.assistant.figures.words import fold

#: What the console calls the source of a file's figure.
FILE_TOOL = "attached_file"
FILE_LABEL = "Attached file"

_PART = re.compile(
    r'<attachment trust="untrusted" name="(?P<name>[^"]*)">\n(?P<body>.*?)\n</attachment>', re.S
)
#: Lines a table summary puts before its rows, and the note of a cut file:
#: they give the size of the file and are no rows of it.
_NOTE = re.compile(r"^(?:CSV table: .*|\[(?:truncated|cut): .*\])$")
_SEPARATORS = ",;\t|"
#: Lines read to find the header of a table.
_LOOK_LINES = 12
#: Column headers, folded, that name the instrument or the day of a row.
_TICKER_HEADER = re.compile(
    r"(?:ticker|symbol|instrument|stock|security|μετοχη|συμβολο)(?: code| id)?"
)
_NAME_HEADER = re.compile(r"(?:name|company|description|ονομα|εταιρεια)")
_DAY_HEADER = re.compile(r"(?:trade |settlement |close )?(?:date|day|ημερομηνια|ημερα)")
_CODE = re.compile(r"[A-Z0-9][A-Z0-9.-]{0,11}")


def read_parts(parts: Sequence[str]) -> list[tuple[str, str]]:
    """``(name, text)`` of each attached text file in the model's prompt."""
    return [(m["name"], m["body"]) for part in parts for m in _PART.finditer(part)]


def as_tools(files: Sequence[tuple[str, str]]) -> list[ToolData]:
    """Each file as a source of figures, next to the turn's tool calls."""
    return [ToolData("", FILE_TOOL, {}, _content(text), file=name) for name, text in files]


def _content(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        pass
    lines = text.splitlines()
    rows = _table([line for line in lines if line.strip() and not _NOTE.match(line)])
    if rows is None:
        return lines
    return [*(line for line in lines if _NOTE.match(line)), *rows]


def _table(lines: Sequence[str]) -> list[dict[str, Any]] | None:
    """The rows of a delimited table by column header, or None."""
    if len(lines) < 2:
        return None
    for separator in _SEPARATORS:
        counts = {line.count(separator) for line in lines[:_LOOK_LINES]}
        if min(counts) == 0:
            continue
        try:
            cells = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=separator))
        except csv.Error:
            continue
        width = len(cells[0])
        if width < 2 or any(len(row) != width for row in cells[:_LOOK_LINES]):
            continue
        header = [c.strip().strip("*") for c in cells[0]]
        if sum(any(ch.isdigit() for ch in c) for c in header) > width / 2:
            continue  # rows with no header: the columns say nothing
        return [_row(header, row) for row in cells[1:] if not _rule(row)]
    return None


def _rule(row: Sequence[str]) -> bool:
    """The ``|---|---|`` line of a markdown table."""
    return all(set(c.strip()) <= set("-: ") for c in row)


def _row(header: Sequence[str], cells: Sequence[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, raw in zip(header, cells, strict=False):
        cell = raw.strip()
        words = fold(key_words(name) if name.isascii() else name)
        if _TICKER_HEADER.fullmatch(words) and (_CODE.fullmatch(cell) or TICKER.fullmatch(cell)):
            out["ticker"] = cell
        elif _NAME_HEADER.fullmatch(words):
            out["name"] = cell
        elif _DAY_HEADER.fullmatch(words):
            day = written_day(cell)
            out["date"] = day.isoformat() if day else cell
        elif name:
            out[name] = cell
    return out


__all__ = ["FILE_LABEL", "FILE_TOOL", "as_tools", "read_parts"]
