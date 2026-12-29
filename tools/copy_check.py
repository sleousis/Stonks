"""Hold the words outside the console to the vocabulary
(REQ-UX-COPY-1, REQ-UX-COPY-4, REQ-UX-COPY-6, REQ-UX-MONEY-5).

``web/scripts/check-copy.mjs`` reads the console. This check reads the other
places people meet the same words, against the same list
(``web/scripts/copy-words.json``, from docs/design/vocabulary.md):

- ``cli``: the help of every ``stonks`` command and option;
- ``alerts``: every ``title``, ``message``, ``detail``, ``label`` and other shown text the app
  hands to a notification, a job or a card, and all of Telegram;
- ``assistant``: what the assistant shows or is told to say;
- ``mcp``: the MCP tools, their options and prompts;
- ``guides``: the pages written for traders, see ``GUIDES``.

The rules: no system word that has a trader word, "live" only for real money,
no internal id, no em dash, and no "item(s)". Code is not prose: text in
backticks, command names, options and field names are left out, and so are
the docs for people who run or build Stonks (docs/operations.md and friends),
which name the parts of the system on purpose.

    uv run python -m tools.copy_check            # exit 1 on a problem
    uv run python -m tools.copy_check --warn     # print, always exit 0
"""

from __future__ import annotations

import argparse
import ast
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
WORDS = Path("web/scripts/copy-words.json")

#: Pages written for traders. The rest of docs/ is for people who run or
#: build Stonks.
GUIDES: tuple[str, ...] = (
    "docs/guides/*.md",
    "docs/without-a-broker.md",
    "docs/signup.md",
    "docs/status-page.md",
    "docs/journal.md",
    "docs/calendars.md",
    "docs/look-through.md",
    "docs/moves-together.md",
    "docs/breadth.md",
    "docs/tax.md",
    "docs/assistant.md",
)

#: Folders where every sentence in the code is read by people.
SPOKEN: dict[str, tuple[str, ...]] = {
    "alerts": ("src/stonks/telegram", "src/stonks/notify"),
    "assistant": ("src/stonks/assistant",),
    "mcp": ("src/stonks/mcp",),
}
#: In these, docstrings are read too: they are the MCP tools' descriptions.
DOCSTRINGS = ("src/stonks/mcp/tools", "src/stonks/mcp/prompts.py")
#: Not shown to anybody: test doubles and the model's own exam.
SKIP = (
    "src/stonks/assistant/fake.py",
    "src/stonks/assistant/fake_ollama.py",
    "src/stonks/assistant/evals.py",
    "src/stonks/assistant/eval_chat.py",
)
#: Keyword arguments that carry a text people read, anywhere in the app.
SHOWN_KEYWORDS = frozenset({"title", "message", "body", "fix", "headline", "detail", "label"})

#: Files that may say a system word, with the reason. Keep this short.
ALLOW: dict[str, tuple[str, ...]] = {
    # "Daily tick" is the part's name on the status page. Its stored history
    # hangs on the name, so a rename would lose it.
    "docs/status-page.md": ("tick",),
}

EM_DASH = "\N{EM DASH}"
_INTERNAL_ID = re.compile(r"(?<![\w.])(?:sub|pf|tk|tok|usr|rec)_(?!id\b)[0-9a-z]+")
_LAZY_PLURAL = re.compile(r"[a-z]\(s\)")
_COUNTED_LAZILY = re.compile(r"\{\} (?:[\w-]+ )*[\w-]+\(s\)")
_SQL = re.compile(
    r"\s*(SELECT|INSERT|UPDATE|DELETE|FROM|WHERE|AND|OR|JOIN|LEFT|WITH|CREATE|ALTER)\b"
)
#: What is code inside a sentence: backticks, options, paths, fields, quoted
#: values, a command as it is typed, and alternatives written ``a|b``.
_CODE = (
    re.compile(r"``.*?``|`[^`]*`", re.DOTALL),
    re.compile(r"\\?\[[a-z_.]+\]"),
    re.compile(r"(?<!\w)'[\w.|-]+'|\"[\w.|-]+\""),
    re.compile(r"\bstonks(?: [a-z][\w-]*)+"),
    re.compile(r"(?<![\w-])--?[a-z][\w-]*"),
    re.compile(r"[\w-]+(?:\s*\|\s*[\w-]+)+"),
    re.compile(r"\S*[/\\]\S*"),
    re.compile(r"\b\w*_\w*\b|\b\w+=\S+"),
)


@dataclass(frozen=True)
class Text:
    surface: str
    where: str
    text: str


@dataclass(frozen=True)
class Problem:
    where: str
    rule: str
    message: str

    def __str__(self) -> str:
        return f"{self.where}: [{self.rule}] {self.message}"


class Words:
    """The shared word list, compiled."""

    def __init__(self, root: Path = ROOT) -> None:
        raw: dict[str, Any] = json.loads((root / WORDS).read_text(encoding="utf-8"))
        self.rules = [
            (r["id"], re.compile(r["re"], re.IGNORECASE), r["say"])
            for r in raw["words"]
            if r.get("only") != "console"
        ]
        self.live = [re.compile(p, re.IGNORECASE) for p in raw["live"]]

    @staticmethod
    def _lazy(text: Text, at: int) -> Problem:
        near = _near(text.text, at)
        return Problem(text.where, "plural", f'"{near}": the word follows the number')

    def check(self, text: Text) -> Iterator[Problem]:
        """Every rule one text breaks."""
        said = text.text
        lazy = _LAZY_PLURAL.search(said)
        if text.surface == "counts":
            if lazy:
                yield self._lazy(text, lazy.start())
            return
        if EM_DASH in said:
            yield Problem(text.where, "dash", "em dash, use a comma, a colon or two sentences")
        if lazy:
            yield self._lazy(text, lazy.start())
        prose = strip_code(said)
        if found := _INTERNAL_ID.search(said if text.surface == "alerts" else prose):
            yield Problem(text.where, "id", f'"{found.group()}": say its name')
        for rule, pattern, say in self.rules:
            if match := pattern.search(prose):
                yield Problem(text.where, rule, f'"{_near(prose, match.start())}": say "{say}"')
        rest = re.sub(r"\bLIVE\b", " ", prose)
        for phrase in self.live:
            rest = phrase.sub(" ", rest)
        if match := re.search(r"\blive\b", rest, re.IGNORECASE):
            yield Problem(
                text.where, "live", f'"{_near(rest, match.start())}": "live" is real money only'
            )


def _near(text: str, at: int) -> str:
    return " ".join(text[max(0, at - 25) : at + 35].split())


def strip_code(text: str) -> str:
    for pattern in _CODE:
        text = pattern.sub(" ", text)
    return text


def cli_texts() -> Iterator[Text]:
    """The help of every command and option of the real CLI."""
    import typer.main

    from stonks.cli import app

    def walk(command: Any, path: str) -> Iterator[Text]:
        # A typer help text keeps Rich's escapes (`\\[lab]`), which nobody sees.
        for text in (command.help, command.epilog):
            if text:
                yield Text("cli", path, text)
        for param in command.params:
            if said := getattr(param, "help", None):
                yield Text("cli", f"{path} {param.opts[0]}", said)
        for name, sub in getattr(command, "commands", {}).items():
            yield from walk(sub, f"{path} {name}")

    yield from walk(typer.main.get_command(app), "stonks")


def _literal(node: ast.AST) -> str | None:
    """A string in the code, the values of an f-string as ``{}``."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "{}"
            for v in node.values
        )
    return None


def _strings(node: ast.AST) -> Iterator[tuple[int, str]]:
    """Every string under a node, an f-string once and whole."""
    if (text := _literal(node)) is not None:
        yield getattr(node, "lineno", 0), text
        return
    for child in ast.iter_child_nodes(node):
        yield from _strings(child)


def _docstrings(tree: ast.AST) -> dict[int, str]:
    """Docstrings by line."""
    found = {}
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if not isinstance(body, list) or not body or not isinstance(body[0], ast.Expr):
            continue
        if (text := _literal(body[0].value)) is not None:
            found[body[0].value.lineno] = text
    return found


def is_prose(text: str) -> bool:
    """A sentence or a label of two words, not a key, a path or a query."""
    return " " in text.strip() and not _SQL.match(text) and bool(re.search(r"[a-z]{3}", text))


def _logged(tree: ast.AST) -> set[int]:
    """Lines of log calls: operators read the log, not traders."""
    lines: set[int] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in {"log", "logger", "_log"}
        ):
            lines.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    return lines


def spoken_texts(surface: str, file: str, source: str) -> Iterator[Text]:
    """Every sentence in a file whose job is to talk to people."""
    tree = ast.parse(source)
    docs = _docstrings(tree)
    logged = _logged(tree)
    # A module's own docstring is for its maintainers, also where tools' are read.
    module = ast.get_docstring(tree, clean=False)
    read_docs = file.startswith(DOCSTRINGS)
    for line, text in _strings(tree):
        if line in logged or text == module or (docs.get(line) == text and not read_docs):
            continue
        if is_prose(text):
            yield Text(surface, f"{file}:{line}", text)


def keyword_texts(file: str, source: str) -> Iterator[Text]:
    """``title=``, ``message=`` and the like, in every other file of the app."""
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        for keyword in node.keywords:
            if keyword.arg in SHOWN_KEYWORDS:
                for line, text in _strings(keyword.value):
                    if is_prose(text):
                        yield Text("alerts", f"{file}:{line}", text)


def counted_texts(file: str, source: str) -> Iterator[Text]:
    """Every sentence that counts with a lazy plural ("{} order(s)"), in any
    file: a check's detail or a refusal reaches people through a variable."""
    for line, text in _strings(ast.parse(source)):
        if _COUNTED_LAZILY.search(text):
            yield Text("counts", f"{file}:{line}", text)


def guide_texts(file: str, source: str) -> Iterator[Text]:
    """The prose of a page, line by line, without its code blocks."""
    fenced = False
    for number, line in enumerate(source.splitlines(), 1):
        if re.match(r"\s*(```|~~~)", line):
            fenced = not fenced
        elif not fenced:
            # A link's address is a path, its words are prose.
            yield Text("guides", f"{file}:{number}", re.sub(r"\]\([^)]*\)", "]", line))


def texts(root: Path = ROOT) -> Iterator[Text]:
    """Everything people read outside the console."""
    spoken = {folder: name for name, folders in SPOKEN.items() for folder in folders}
    for path in sorted((root / "src" / "stonks").rglob("*.py")):
        file = path.relative_to(root).as_posix()
        if file in SKIP:
            continue
        source = path.read_text(encoding="utf-8")
        surface = next((n for f, n in spoken.items() if file.startswith(f + "/")), None)
        if surface:
            yield from spoken_texts(surface, file, source)
        else:
            yield from keyword_texts(file, source)
            yield from counted_texts(file, source)
    for pattern in GUIDES:
        for path in sorted(root.glob(pattern)):
            yield from guide_texts(
                path.relative_to(root).as_posix(), path.read_text(encoding="utf-8")
            )
    if root == ROOT:
        yield from cli_texts()


def check(found: Iterable[Text], words: Words) -> list[Problem]:
    return [
        problem
        for text in found
        for problem in words.check(text)
        if problem.rule not in ALLOW.get(text.where.split(":")[0], ())
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--warn", action="store_true", help="print the problems, exit 0")
    args = parser.parse_args(argv)
    problems = check(texts(), Words())
    for problem in problems:
        print(problem)
    print(f"copy check: {len(problems)} problem{'' if len(problems) == 1 else 's'}")
    return 1 if problems and not args.warn else 0


if __name__ == "__main__":
    raise SystemExit(main())
