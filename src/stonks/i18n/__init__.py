"""Server words in the reader's language (REQ-QUAL-I18N-9).

The server writes its plain error sentences and notifications in English.
Each language has three catalogues here, ``errors_<language>.json``,
``notifications_<language>.json`` and ``emails_<language>.json``: the
English sentence, with ``{0}``, ``{1}`` where a name or a figure goes, to
the same sentence in that language. A new language is three more files. The
files are read once.

A sentence the catalogue does not know stays English, whole: a text half in
one language is worse than an English one.
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path
from typing import Literal

Part = Literal["errors", "notifications", "emails"]

SOURCE = "en"
#: A template needs this many letters outside its holes to be matched, so
#: "{0}: {1}" never takes a sentence it does not know.
MIN_LETTERS = 3
#: Names and headlines from outside end up in these texts, so the work on one
#: text is bounded. Past a limit it stays in English.
MAX_TEXT = 4000
MAX_SENTENCES = 24
#: Sentences one entry may span: the longest has 4, plus full stops in names.
MAX_RUN = 8
#: How deep a part of a part is looked up.
MAX_DEPTH = 2

_HERE = Path(__file__).parent
_HOLE = re.compile(r"\{(\d+)\}")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def catalogue_path(part: Part, language: str) -> Path:
    return _HERE / f"{part}_{language}.json"


def languages() -> tuple[str, ...]:
    """Every language with a catalogue, next to English."""
    return tuple(sorted(p.stem.rpartition("_")[2] for p in _HERE.glob("errors_*.json")))


def holes(text: str) -> set[str]:
    return set(_HOLE.findall(text))


class _Template:
    """A sentence with holes. It is matched left to right, one ``find`` per
    fixed piece, and each hole takes the least it can. The time grows with the
    length of the text and never more, whatever words are in it."""

    def __init__(self, source: str, target: str) -> None:
        self.target = target
        self._names = [m[1] for m in _HOLE.finditer(source)]
        self._first, *self._rest = _HOLE.split(source)[::2]

    def match(self, text: str) -> dict[str, str] | None:
        """What each hole holds, or ``None`` when ``text`` is another sentence."""
        if not text.startswith(self._first):
            return None
        at, found = len(self._first), dict[str, str]()
        for i, (name, piece) in enumerate(zip(self._names, self._rest, strict=True)):
            if i == len(self._rest) - 1:
                end = len(text) - len(piece)
                if end <= at or not text.endswith(piece):
                    return None
            else:
                end = text.find(piece, at + 1)
                if end < 0:
                    return None
            if found.setdefault(name, text[at:end]) != text[at:end]:
                return None
            at = end + len(piece)
        return found


class Catalogue:
    def __init__(self, texts: dict[str, str]) -> None:
        self._texts = texts
        templates: list[tuple[int, _Template]] = []
        for source, target in texts.items():
            letters = sum(c.isalpha() for c in _HOLE.sub("", source))
            if holes(source) and letters >= MIN_LETTERS:
                templates.append((letters, _Template(source, target)))
        # The most exact template first: it leaves the least to its holes.
        templates.sort(key=lambda p: -p[0])
        self._templates = [t for _, t in templates]

    def sentence(self, text: str, depth: int = 0) -> str | None:
        """``text`` in this language, or ``None`` when it is not known."""
        exact = self._texts.get(text)
        if exact is not None:
            return exact
        for template in self._templates:
            found = template.match(text)
            if found is not None:
                # A part may be words of its own: "3 orders", "every portfolio".
                said = {name: self._part(value, depth + 1) for name, value in found.items()}
                return _HOLE.sub(lambda m, said=said: said[m[1]], template.target)
        return None

    def _part(self, value: str, depth: int) -> str:
        if depth > MAX_DEPTH or not value.strip():
            return value
        return self.text(value, depth) or value

    def text(self, text: str, depth: int = 0) -> str | None:
        """Like :meth:`sentence`, and a text of several known sentences too.
        ``None`` when one of them is not known, or when the text is longer
        than any Stonks writes."""
        if len(text) > MAX_TEXT:
            return None
        whole = self._texts.get(text)
        if whole is not None:
            return whole
        if "\n" in text:  # an email: its lines are part of its layout
            lines = self.sentence(text.rstrip("\n"), depth)
            return None if lines is None else lines + text[len(text.rstrip("\n")) :]
        parts = [p for p in _SENTENCE.split(text) if p]
        if 1 < len(parts) <= MAX_SENTENCES:
            out: list[str] = []
            i = 0
            while i < len(parts):
                step = self._joined(parts, i, depth)
                if step is None:
                    break
                out.append(step[0])
                i += step[1]
            else:
                return " ".join(out)
        return self.sentence(text, depth)

    def _joined(self, parts: list[str], start: int, depth: int) -> tuple[str, int] | None:
        """The shortest run of parts from ``start`` that is one entry: an
        entry may hold several sentences, and a name may hold a full stop."""
        for end in range(start + 1, min(start + MAX_RUN, len(parts)) + 1):
            said = self.sentence(" ".join(parts[start:end]), depth)
            if said is not None:
                return said, end - start
        return None


@cache
def catalogue(part: Part, language: str) -> Catalogue | None:
    path = catalogue_path(part, language)
    if language == SOURCE or not path.is_file():
        return None
    texts = _texts(part, language)
    if part == "emails":  # a security email holds a notification's words
        texts = _texts("notifications", language) | texts
    return Catalogue(texts)


def _texts(part: Part, language: str) -> dict[str, str]:
    path = catalogue_path(part, language)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def read_catalogues(part: Part) -> None:
    """Read ``part`` in every language now, before a write transaction needs it."""
    for language in languages():
        catalogue(part, language)


def translated(part: Part, text: str, language: str | None) -> str:
    """``text`` in ``language``, or unchanged when it has no such words."""
    if not text or language is None:
        return text
    found = catalogue(part, language)
    return (found.text(text) if found else None) or text


def said_in_every_language(text: str) -> dict[str, str] | None:
    """An error sentence in English and in each language that knows it."""
    said = {}
    for language in languages():
        found = catalogue("errors", language)
        other = found.text(text) if found else None
        if other is not None:
            said[language] = other
    return {SOURCE: text, **said} if said else None
