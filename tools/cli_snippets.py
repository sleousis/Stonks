"""Check every ``stonks`` command shown in the guides against the real CLI
(REQ-API-DOCS-11).

A guide that shows ``stonks ingest prices --ticker AAPL.US`` after the
option became ``--tickers`` sends people to an error. This check reads the
guides, finds each ``stonks`` (or ``uv run stonks``) command in code blocks
and inline code, walks the real command tree and fails when a subcommand
or an option does not exist.

    uv run python -m tools.cli_snippets            # the guides, exit 1 on a problem
    uv run python -m tools.cli_snippets FILE...    # just these files

What it checks: each subcommand name and each ``--option`` (and ``-x``)
token. Placeholders (``ID``, ``<id>``, ``...``), optional parts in
brackets and alternatives written ``a|b`` are allowed. Commands that pass
their arguments on to another parser (``stonks schedule``) get their
subcommand checked but not their options.
"""

from __future__ import annotations

import re
import shlex
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

#: The guides: every Markdown page people follow. Generated references,
#: reviews, research notes, plans and requirement rows are not guides.
GUIDE_GLOBS: tuple[str, ...] = (
    "README.md",
    "CONTRIBUTING.md",
    "docs/*.md",
    "docs/runbooks/*.md",
    "docs/strategies/*.md",
)
#: The MCP reference is generated from the code, so it cannot drift by
#: hand. The roadmap is a plan and a history, so it names commands that are not
#: built yet or were renamed since.
SKIP: frozenset[str] = frozenset({"docs/mcp.md", "docs/roadmap.md"})

_FENCE = re.compile(r"^\s*(```|~~~)")
_INLINE = re.compile(r"`([^`\n]+)`")
#: A command starts the line or the code span: ``stonks`` or ``uv run
#: stonks``, after an optional shell prompt and ``NAME=value`` settings.
_START = re.compile(r"^\s*(?:[$>]\s+)?(?:[A-Z_][A-Z0-9_]*=\S*\s+)*(?:uv run\s+)?stonks(?=\s|$)")
#: Shell words that end the command.
_ENDS = frozenset({"|", "||", "&&", ";", ">", ">>", "2>&1", "#"})


@dataclass(frozen=True)
class Snippet:
    path: str
    line: int
    words: tuple[str, ...]
    text: str


@dataclass(frozen=True)
class Problem:
    snippet: Snippet
    message: str

    def __str__(self) -> str:
        return f"{self.snippet.path}:{self.snippet.line}: {self.message} in `{self.snippet.text}`"


def _words(text: str) -> tuple[str, ...] | None:
    """The words after ``stonks``, or ``None`` when ``text`` holds no
    ``stonks`` command."""
    match = _START.search(text)
    if match is None:
        return None
    rest = text[match.end() :]
    try:
        tokens = shlex.split(rest, comments=False, posix=True)
    except ValueError:
        tokens = rest.split()
    words: list[str] = []
    for token in tokens:
        if token in _ENDS or token.startswith("#"):
            break
        words.append(token)
    return tuple(words)


def extract(text: str, path: str = "<text>") -> list[Snippet]:
    """Every ``stonks`` command in a Markdown page: whole lines in fenced
    blocks, and inline code spans in the prose."""
    found: list[Snippet] = []
    in_fence = False
    pending = ""
    pending_line = 0
    for number, line in enumerate(text.splitlines(), start=1):
        if _FENCE.match(line):
            in_fence = not in_fence
            pending = ""
            continue
        if in_fence:
            # A trailing backslash continues the command on the next line.
            if pending:
                line = pending + " " + line.strip()
            else:
                pending_line = number
            if line.rstrip().endswith("\\"):
                pending = line.rstrip()[:-1]
                continue
            pending = ""
            words = _words(line)
            if words is not None:
                found.append(Snippet(path, pending_line, words, line.strip()))
            continue
        for span in _INLINE.findall(line):
            words = _words(span)
            if words is not None:
                found.append(Snippet(path, number, words, span.strip()))
    return found


def _placeholder(word: str) -> bool:
    """``ID``, ``<id>``, ``...``, ``YYYY-MM-DD``: stand-ins, not real words."""
    return (
        word in {"...", "…"}
        or word.startswith(("<", "{"))
        or (word.isupper() and not word.startswith("-"))
        or "YYYY" in word
    )


def _option_names(command: Any) -> set[str]:
    names = {"--help"}
    for param in getattr(command, "params", []):
        names.update(getattr(param, "opts", []))
        names.update(getattr(param, "secondary_opts", []))
    return names


def _option_width(command: Any, word: str) -> int | None:
    """How many words ``word`` and its value take on ``command``, or
    ``None`` when ``command`` has no such option."""
    name = word.split("=", 1)[0]
    for param in getattr(command, "params", []):
        if name in [*getattr(param, "opts", []), *getattr(param, "secondary_opts", [])]:
            takes_value = not getattr(param, "is_flag", False) and "=" not in word
            return 2 if takes_value else 1
    return None


def _passes_through(command: Any) -> bool:
    settings = getattr(command, "context_settings", None) or {}
    return bool(settings.get("ignore_unknown_options") or settings.get("allow_extra_args"))


def check(snippet: Snippet, root: Any) -> list[Problem]:
    """The problems with one command against the command tree at ``root``."""
    problems: list[Problem] = []
    command = root
    path = ["stonks"]
    words = [w.strip("[]()") for w in snippet.words]
    words = [w for w in words if w]
    index = 0
    # Walk the subcommands.
    while index < len(words) and hasattr(command, "commands"):
        word = words[index]
        if word.startswith("-"):
            # The group's own options come before the subcommand:
            # ``stonks --as ann@example.com users list``.
            width = _option_width(command, word)
            if width is None:
                break
            index += width
            continue
        if _placeholder(word):
            break
        choices = [part for part in word.split("|") if part]
        unknown = [c for c in choices if c not in command.commands]
        if unknown:
            problems.append(Problem(snippet, f"`{' '.join(path)}` has no command `{unknown[0]}`"))
            return problems
        if len(choices) > 1:
            # ``show|report|promote``: each exists, and the options below
            # may belong to any of them, so stop here.
            return problems
        command = command.commands[word]
        path.append(word)
        index += 1
    if _passes_through(command):
        return problems
    known = _option_names(command)
    for word in words[index:]:
        for part in word.split("|"):
            if not part.startswith("-") or part in {"-", "--"} or _is_number(part):
                continue
            name = part.split("=", 1)[0]
            if name not in known:
                problems.append(Problem(snippet, f"`{' '.join(path)}` has no option `{name}`"))
    return problems


def _is_number(word: str) -> bool:
    try:
        float(word)
    except ValueError:
        return False
    return True


def guide_paths(root: Path = ROOT) -> list[Path]:
    paths: set[Path] = set()
    for pattern in GUIDE_GLOBS:
        paths.update(root.glob(pattern))
    return sorted(p for p in paths if p.relative_to(root).as_posix() not in SKIP)


def scan(paths: Iterable[Path], command: Any, root: Path = ROOT) -> list[Problem]:
    problems: list[Problem] = []
    for path in paths:
        try:
            name = path.resolve().relative_to(root).as_posix()
        except ValueError:
            name = path.as_posix()
        for snippet in extract(path.read_text(encoding="utf-8"), name):
            problems.extend(check(snippet, command))
    return problems


def stonks_command() -> Any:
    """The real ``stonks`` command tree."""
    import typer

    from stonks.cli import app

    return typer.main.get_command(app)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    paths = [Path(a) for a in args] if args else guide_paths()
    problems = scan(paths, stonks_command())
    for problem in problems:
        print(problem)
    if problems:
        print(
            f"{len(problems)} command(s) in the guides do not match the CLI. "
            "Fix the guide, or the CLI if it lost an option by mistake."
        )
        return 1
    print(f"Checked the stonks commands in {len(paths)} guide(s): all match the CLI.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
