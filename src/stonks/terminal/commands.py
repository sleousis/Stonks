"""The slash commands of ``stonks chat``, and what completes them.

The commands are fixed. What they take is not: models, skills and chats
come from the app (:class:`Offers`), so a skill you wrote in the console is
a command here. Case, ``-`` and ``_`` never matter, as in the console.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from stonks.terminal.clean import clean_line


@dataclass(frozen=True)
class Command:
    name: str
    about: str
    takes: str = ""
    aliases: tuple[str, ...] = ()


COMMANDS: tuple[Command, ...] = (
    Command("help", "Keys and commands", aliases=("shortcuts",)),
    Command("new", "Start a new chat", aliases=("clear",)),
    Command("chats", "List your chats, or open one", "number or words", ("open", "history")),
    Command("search", "Search what was said in your chats", "words"),
    Command("model", "List the models, or pick one for this chat", "name"),
    Command("skills", "List the skills, or pick one for this chat", "name or none", ("skill",)),
    Command("stop", "Stop the answer, say no to a card or take back waiting messages"),
    Command("export", "Save this chat as a file (.md or .json)", "file"),
    Command("quit", "Leave. An answer that runs goes on in the console", aliases=("exit", "q")),
)

_TYPED = re.compile(r"/([\w:-]+)(?:\s+(.*))?", re.S)


def _key(name: str) -> str:
    return re.sub(r"[-_:\s]", "", name.casefold())


def typed(text: str) -> tuple[str, str] | None:
    """``/name rest`` as its two parts, else ``None``."""
    match = _TYPED.fullmatch(text.strip())
    return (match[1], (match[2] or "").strip()) if match else None


def command(name: str) -> Command | None:
    key = _key(name)
    return next((c for c in COMMANDS if key in map(_key, (c.name, *c.aliases))), None)


@dataclass(frozen=True)
class Choice:
    """One thing the app offers. ``name`` is what a person types."""

    id: str
    name: str
    about: str = ""


def pick(choices: Iterable[Choice], words: str) -> Choice | None:
    """The choice ``words`` names: its id, its name or their only start."""
    key, every = _key(words), list(choices)
    exact = [c for c in every if key in (_key(c.id), _key(c.name))]
    if exact:
        return exact[0]
    starts = [
        c for c in every if key and (_key(c.id).startswith(key) or _key(c.name).startswith(key))
    ]
    return starts[0] if len(starts) == 1 else None


@dataclass
class Offers:
    """What the app offers now."""

    models: list[Choice] = field(default_factory=list[Choice])
    skills: list[Choice] = field(default_factory=list[Choice])
    #: The last list shown, so ``/chats 2`` opens its second row.
    chats: list[Choice] = field(default_factory=list[Choice])

    def matches(self, text: str) -> list[tuple[str, str, str]]:
        """Completions of ``text``: what replaces the last word, and what
        it is. Only for a line that starts with a slash."""
        if not text.startswith("/") or "\n" in text:
            return []
        name, space, rest = text[1:].partition(" ")
        if not space:
            return self._names(name)
        known = command(name)
        if known is None:
            return []
        lists = {"model": self.models, "skills": self.skills, "chats": self.chats}
        key = _key(rest)
        rows = [
            (c.id if known.name == "model" else c.name, c.about, c)
            for c in lists.get(known.name, [])
        ]
        if known.name == "chats":
            rows = [(str(n), c.name, c) for n, c in enumerate(self.chats, 1)]
        if known.name == "skills":
            rows.append(("none", "No skill in this chat", Choice("", "none")))
        return [(t, about, rest) for t, about, c in rows if key in _key(t) or key in _key(c.name)]

    def _names(self, typed_name: str) -> list[tuple[str, str, str]]:
        key = _key(typed_name)
        rows = [(c.name, c.about, (c.name, *c.aliases)) for c in COMMANDS]
        rows += [(s.name, s.about, (s.name,)) for s in self.skills if command(s.name) is None]
        found = [
            (n, a, names) for n, a, names in rows if any(_key(x).startswith(key) for x in names)
        ]
        return [(f"/{n}", about, f"/{typed_name}") for n, about, _ in found]


def models_of(rows: Iterable[Mapping[str, Any]]) -> list[Choice]:
    return [
        Choice(
            str(m["id"]),
            clean_line(m.get("label") or m["id"], 60),
            clean_line(m.get("state_text"), 80),
        )
        for m in rows
    ]


def skills_of(rows: Iterable[Mapping[str, Any]]) -> list[Choice]:
    return [
        Choice(str(s["id"]), clean_line(s["name"], 64), clean_line(s.get("description"), 200))
        for s in rows
        if not s.get("deleted")
    ]
