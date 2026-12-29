"""How an answer is laid out: its lines, sentences, headings, list items and
table cells, as positions in the text."""

from __future__ import annotations

import re
from collections.abc import Sequence

from stonks.assistant.figures.words import fold

Span = tuple[int, int]

_ITEM = re.compile(r"\s*(?:[-*+•]|\d{1,3}[.)])\s+")
_HEADING = re.compile(r"\s{0,3}(?P<level>#{1,6})\s")
_BOLD_LINE = re.compile(r"\s*(?:\*\*|__)[^*_]+(?:\*\*|__)\s*:?\s*")
_RULE_LINE = re.compile(r"\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*")
_SENTENCE_END = re.compile(r"(?<!\bvs)(?<!\be\.g)(?<!\bi\.e)(?<!\bapprox)[.!?](?=\s|$)")
_NEXT_WORD = re.compile(r"\s+([^\W\d_])")

#: How deep a line stands. A heading holds what follows it until the next
#: heading of its level, a bold line until the next bold line, and a list
#: item the items further in.
HEADING_DEPTH, BOLD_DEPTH, TEXT_DEPTH = -20, -1, 0


def lines_of(text: str) -> list[Span]:
    out: list[Span] = []
    at = 0
    for line in text.splitlines(keepends=True):
        out.append((at, at + len(line.rstrip("\r\n"))))
        at += len(line)
    return out


def depth_of(line: str) -> tuple[int, int]:
    """``(depth, where the words start)`` of one line."""
    heading = _HEADING.match(line)
    if heading:
        return HEADING_DEPTH + len(heading["level"]), heading.end()
    item = _ITEM.match(line)
    if item:
        indent = len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())
        return 1 + indent, item.end()
    return (BOLD_DEPTH if _BOLD_LINE.fullmatch(line) else TEXT_DEPTH), 0


def leads_a_list(line: str, depth: int) -> bool:
    """Whether what the line names holds for the lines under it."""
    return depth != TEXT_DEPTH or line.rstrip().rstrip("*_").endswith(":")


def sentences(text: str, span: Span, numbers: Sequence[Span]) -> list[Span]:
    """The sentences in ``span``. The full stop inside a number's unit
    ("3,85 τρισ. δολάρια") ends one only before a capital letter."""
    out: list[Span] = []
    at, end = span
    for m in _SENTENCE_END.finditer(text, *span):
        stop = m.end()
        if any(a < stop <= b for a, b in numbers):
            after = _NEXT_WORD.match(text, stop)
            if after and fold(after[1]) == after[1]:
                continue
        out.append((at, stop))
        at = stop
    if at < end:
        out.append((at, end))
    return out


def table_rows(text: str, lines: Sequence[Span], at: int) -> int:
    """Where the table that starts at line ``at`` ends, or ``at`` when no
    table starts there."""
    if at + 1 >= len(lines) or "|" not in text[slice(*lines[at])]:
        return at
    rule = text[slice(*lines[at + 1])]
    if "|" not in rule or not _RULE_LINE.fullmatch(rule):
        return at
    stop = at + 2
    while stop < len(lines) and "|" in text[slice(*lines[stop])]:
        stop += 1
    return stop


def cells(text: str, line: Span) -> list[Span]:
    """The cells of one table line, without the outer bars."""
    start, end = line
    bars = [i for i in range(start, end) if text[i] == "|" and text[i - 1 : i] != "\\"]
    edges = [start - 1, *bars, end]
    out = [(a + 1, b) for a, b in zip(edges, edges[1:], strict=False)]
    if bars and not text[slice(*out[0])].strip():
        out = out[1:]
    if bars and out and not text[slice(*out[-1])].strip():
        out = out[:-1]
    return out


__all__ = ["Span", "cells", "depth_of", "leads_a_list", "lines_of", "sentences", "table_rows"]
