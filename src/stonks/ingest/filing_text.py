"""Read a company filing as passages that can be quoted with their place.

A filing is one long HTML document. :func:`read_passages` turns it into
short passages in reading order, each with the part, the item (``1A`` risk
factors, ``7`` management's discussion, ``2.02`` earnings) and the nearest
heading it stands under. :func:`select` gives the passages of one item,
:func:`sections` lists the items, and :func:`passage_link` opens the filing
at a passage. The text is data from outside: nothing here acts on it.

Ported from Vibe-Trading, ``agent/src/tools/_sec_filing_text.py``
(third_party/vibe-trading). Copyright (c) 2026 Vibe-Trading Contributors,
MIT. Changed: the whole document is read once into passages, so one read
serves every question about it. Each passage also knows its part, because a
quarterly report uses the same item number in both parts, and its number in
its section. The signature block belongs to no section.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from itertools import chain, pairwise
from urllib.parse import quote

__all__ = [
    "PASSAGE_CHARS",
    "Passage",
    "Section",
    "parse_section",
    "passage_link",
    "read_passages",
    "sections",
    "select",
]

#: The longest passage. Longer paragraphs are cut, at a sentence if they can.
PASSAGE_CHARS = 700

_ITEM_NUMBER = r"[0-9]{1,2}(?:\.[0-9]{2}|[a-z])?"
# The number must be whole: "Item 9.01 of this report" is prose, never Item 9.
# A lettered subpart ("ITEM 9.01(d). Exhibits") still heads the parent item.
_ITEM_HEADING = re.compile(
    rf"^(?i:item\s+({_ITEM_NUMBER}))\b(?!\.[0-9])(?i:\s*\([a-z0-9]{{1,3}}\))?"
    r"(?=\s*[.:\u2013\u2014-]|\s*$|\s+[A-Z])"
)
_PART_HEADING = re.compile(r"^(?i:part\s+(iv|i{1,3}))\b(?=\s*[.:,\u2013\u2014-]|\s*$)")
# A contents table repeats the exact heading with its page number.
_PAGE_NUMBER = re.compile(r"\s(?:\.{2,}\s*)?[0-9]+$")
# An exhibit list entry ("Exhibit 99.1 Press Release ...") is item content.
_EXHIBIT_ENTRY = re.compile(r"exhibit\s+[0-9]+(?:\.[0-9]+)?\s+\S", re.I)
# The report's statutory signing attestation ends the last item.
_SIGNATURE_ATTESTATION = re.compile(
    r"pursuant to the requirements of (?:section 13 or 15\(d\) of )?the securities exchange act of 1934,.{0,80}?"
    r"duly caused this report to be signed",
    re.I | re.S,
)
_SELECTOR = re.compile(
    rf"(?:part\s+(iv|i{{1,3}})\s*[,.]?\s*)?(?:item\s+)?({_ITEM_NUMBER})\.?", re.I
)
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_BLOCKS = _HEADINGS | {"p", "div", "li", "tr", "br", "section", "article", "table", "pre"}
_HIDDEN = frozenset({"head", "script", "style", "template", "noscript", "ix:header", "ix:hidden"})
_VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param"}
    | {"source", "track", "wbr"}
)
_HIDDEN_STYLE = re.compile(r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\b", re.I)
_MAX_HEADING = 160
_SENTENCE_BREAK = re.compile(r"""[.!?]["'\u201d\u2019)\]]* (?=[A-Z0-9"'\u201c\u2018(])""")
_CONTROLS = str.maketrans(dict.fromkeys(range(32), " "))
_PAGE_FOOTER = re.compile(
    r"(?:[^|]+\|\s*(?:\d{4}\s+)?(?:Form\s+[\w ./-]+|(?:10-[KQ]|8-K|20-F|40-F)(?:/A)?)"
    r"\s*\|\s*(?:Page\s+)?|Page\s+)\d+(?:\s+of\s+\d+)?",
    re.I,
)
_LINK_WORDS = 8
#: The last item number a part holds. An annual report reaches the highest.
_LAST_ITEM = {"I": 4, "II": 9, "III": 14, "IV": 16}
_CHUNK = 64 * 1024


@dataclass(frozen=True, slots=True)
class Passage:
    #: ``I`` to ``IV``, or None where the filing has no parts.
    part: str | None
    #: The item number (``1A``, ``2.02``), None before the first item.
    item: str | None
    #: The nearest heading above it.
    heading: str | None
    #: Its place in its section, from 1.
    number: int
    text: str
    #: The heading of its item, as printed.
    title: str | None = None


@dataclass(frozen=True, slots=True)
class Section:
    part: str | None
    item: str
    heading: str | None
    #: How many passages it holds.
    passages: int


def parse_section(value: str) -> tuple[str | None, str]:
    """``(part, item)`` of a section a person named: ``1A``, ``Item 2.02``
    or ``Part II, Item 1A``. ValueError when it names no item."""
    match = _SELECTOR.fullmatch(value.strip())
    if match is None:
        raise ValueError("Name a section by its item number, such as 1A, 7 or 2.02.")
    part = match.group(1)
    return (part.upper() if part else None), match.group(2).upper()


class _FilingHTML(HTMLParser):
    """Blocks of visible text: ``(text, is a heading, is a contents link)``."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, bool, bool]] = []
        self._parts: list[str] = []
        self._hidden_tag = ""
        self._hidden_depth = 0
        self._heading = False
        self._inside_link = False
        self._linked = False
        self._row_depth = 0
        self._body_depth = 0

    def flush(self) -> None:
        text = " ".join("".join(self._parts).translate(_CONTROLS).split())
        short = len(text) <= _MAX_HEADING
        boilerplate = short and (
            _PAGE_FOOTER.fullmatch(text)
            or (self._linked and text.casefold() == "table of contents")
        )
        if text and not boilerplate:
            # Filers often use a styled div or span for a subheading. Table
            # values and short answers to an item stay body text.
            subheading = (
                short
                and not self._row_depth
                and not self._body_depth
                and any(c.isalpha() for c in text)
                and text.casefold() not in {"none", "not applicable", "n/a"}
                and not _EXHIBIT_ENTRY.match(text)
                and not text.rstrip("\"'\u201d\u2019)]").endswith(
                    (".", "!", "?", "\u2026", ";", ",")
                )
            )
            self.blocks.append((text, self._heading or subheading, self._linked))
        self._parts.clear()
        self._linked = False

    def _break(self) -> None:
        if self._row_depth:
            self._parts.append(" ")
        else:
            self.flush()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._hidden_depth:
            if tag == self._hidden_tag:
                self._hidden_depth += 1
            return
        attributes = dict(attrs)
        if tag not in _VOID and (
            tag in _HIDDEN
            or "hidden" in attributes
            or (attributes.get("aria-hidden") or "").lower() == "true"
            or _HIDDEN_STYLE.search(attributes.get("style") or "")
        ):
            self._hidden_tag = tag
            self._hidden_depth = 1
            return
        if tag == "tr":
            self.flush()
            self._row_depth += 1
        elif tag in _BLOCKS:
            self._break()
        if tag in _HEADINGS:
            self._heading = True
        elif tag in {"li", "pre"}:
            self._body_depth += 1
        elif tag in {"td", "th"}:
            self._parts.append(" ")
        elif tag == "a":
            self._inside_link = (attributes.get("href") or "").startswith("#")

    def handle_endtag(self, tag: str) -> None:
        if self._hidden_depth:
            if tag == self._hidden_tag:
                self._hidden_depth -= 1
            return
        if tag == "tr":
            self.flush()
            self._row_depth = max(0, self._row_depth - 1)
        elif tag in _BLOCKS:
            self._break()
        if tag in _HEADINGS:
            self._heading = False
        elif tag in {"li", "pre"}:
            self._body_depth = max(0, self._body_depth - 1)
        elif tag == "a":
            self._inside_link = False

    def handle_data(self, data: str) -> None:
        if not self._hidden_depth:
            self._parts.append(data)
            if self._inside_link and data.strip():
                self._linked = True


def _blocks(html: str) -> Iterator[tuple[str, bool, bool]]:
    parser = _FilingHTML()
    for start in range(0, len(html), _CHUNK):
        parser.feed(html[start : start + _CHUNK])
        yield from parser.blocks
        parser.blocks.clear()
    parser.close()
    parser.flush()
    yield from parser.blocks


def _cut(text: str) -> Iterator[str]:
    """A long paragraph in passages, at the end of a sentence if it can."""
    start = 0
    while len(text) - start > PASSAGE_CHARS:
        end = start + PASSAGE_CHARS
        # balance the last two, so a few trailing words are no passage
        target = min(end, start + (len(text) - start) // 2)
        breaks = _SENTENCE_BREAK.finditer(text, (start + target) // 2, end + 2)
        space = min(
            (match.end() - 1 for match in breaks if match.end() - 1 <= end),
            key=lambda position: abs(position - target),
            default=-1,
        )
        if space < 0:
            space = text.find(" ", target, end + 1)
        if space < 0:
            space = text.rfind(" ", start, end + 1)
        if space < 0:
            yield text[start:end]
            start = end
        else:
            yield text[start:space]
            start = space + 1
    yield text[start:]


def read_passages(html: str) -> list[Passage]:
    """Every visible passage of the document, in reading order."""
    out: list[Passage] = []
    part: str | None = None
    item: str | None = None
    heading: str | None = None
    title: str | None = None
    number = 0
    # One block ahead: a "Signature" label can be body text or a heading, and
    # only the attestation after it says that it ends the item.
    blocks = chain(_blocks(html), [("", False, False)])
    for (text, is_heading, linked), (after, _, _) in pairwise(blocks):
        short = len(text) <= _MAX_HEADING
        found = _ITEM_HEADING.match(text) if short else None
        found_part = _PART_HEADING.match(text) if short else None
        label = text
        if found_part:
            rest = text[found_part.end() :].lstrip(" .:,\u2013\u2014-")
            if rest[:5].casefold() == "item ":
                # one heading for both, or a sentence that points to another item
                found, label = _ITEM_HEADING.match(rest), rest
                if found is None:
                    found_part, label = None, text
        named = found or found_part
        if named and (linked or _PAGE_NUMBER.search(label[named.end() :])):
            continue  # a line of the contents table
        if found_part:
            if found_part.group(1).upper() != part:  # else printed on every page
                part, item, heading, number = found_part.group(1).upper(), None, text, 0
            if found is None:
                continue
        if found:
            if found.group(1).upper() != item:
                named_item = found.group(1).upper()
                item, number, title = named_item, 0, label
                if part and int(re.split(r"\D", named_item)[0]) > _LAST_ITEM[part]:
                    part = None  # the filing names its parts, but not this one
            heading = label
            continue
        signs = _SIGNATURE_ATTESTATION.match(text) or (
            text.casefold().rstrip(":.") in {"signature", "signatures"}
            and _SIGNATURE_ATTESTATION.match(after)
        )
        if signs and item is not None:
            item, number = None, 0
        if is_heading and short:
            heading = text
            continue
        for passage in _cut(text):
            number += 1
            out.append(Passage(part, item, heading, number, passage, title))
    return out


def select(passages: Iterable[Passage], item: str, part: str | None = None) -> list[Passage]:
    """The passages of the first section with this item number, in ``part``
    when it is given. A filing that does not name the part of the section
    still answers. Empty when the document has none."""
    rows = [p for p in passages if p.item == item]
    if part is not None:
        rows = [p for p in rows if p.part == part] or [p for p in rows if p.part is None]
    out: list[Passage] = []
    for p in rows:
        # the number starts again where the same item comes back later
        if out and (p.part != out[0].part or p.number <= out[-1].number):
            break
        out.append(p)
    return out


def sections(passages: Sequence[Passage]) -> list[Section]:
    """The items the document holds, in order."""
    out: list[Section] = []
    for p in passages:
        if p.item is None:
            continue
        if p.number > 1 and out:
            out.pop()
        out.append(Section(p.part, p.item, p.title, p.number))
    return out


def passage_link(url: str, text: str) -> str:
    """``url`` opened at the passage: a text fragment of its first words. A
    browser that finds no match shows the document from the top."""
    words = " ".join(text.split()[:_LINK_WORDS])
    if not words:
        return url
    return f"{url}#:~:text={quote(words, safe='').replace('-', '%2D')}"
