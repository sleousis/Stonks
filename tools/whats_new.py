"""Check the What's new notes, and remind a pull request that has none.

    uv run python -m tools.whats_new                        # check every note
    python3 -m tools.whats_new remind --files changed.txt   # CI, warns only

The check reads ``src/stonks/whats_new/notes`` and fails when a file does not
load, a text is too long, a note has too many sentences, a word is too
technical, a link opens no page in the menu, or a version is not in the
changelog. ``tests/unit/test_whats_new_notes.py`` runs it on every note.

The reminder prints one GitHub warning when console files changed and no note
did. It always exits 0: plenty of changes have nothing to tell. It uses only
the standard library, so CI can run it before installing anything.

The writing rules are in CONTRIBUTING.md, "Tell people what changed".
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from stonks.whats_new import Note

ROOT = Path(__file__).resolve().parents[1]
NOTES = "src/stonks/whats_new/notes/"
NAV_ITEMS = ROOT / "web" / "src" / "app" / "shell" / "nav-items.ts"
CHANGELOG = ROOT / "CHANGELOG.md"

#: Greek runs longer than English for the same sentence.
MAX_TITLE = {"en": 60, "el": 75}
MAX_BODY = {"en": 300, "el": 380}
MAX_SENTENCES = 3

#: Words a person who trades never needs, as whole words in any case.
BANNED_WORDS: tuple[str, ...] = (
    *("api", "apis", "endpoint", "endpoints", "database", "databases", "cache", "cached"),
    *("backend", "frontend", "server", "servers", "sync job", "cron", "scheduler"),
    *("pull request", "commit", "commits", "merge", "merged", "repo", "repository"),
    *("deploy", "deployed", "deployment", "refactor", "refactored", "migration", "schema"),
    *("config", "configuration", "environment variable", "parameter", "parameters"),
    *("json", "csv", "sql", "http", "https", "url", "html", "css", "toml", "cli", "mcp"),
    *("token", "tokens", "webhook", "oauth", "payload", "timeout", "latency", "query"),
    *("idempotent", "idempotency", "asynchronous", "regression", "exception", "null"),
    *("python", "typescript", "angular", "docker", "container", "containers", "script"),
    # What we never promise.
    *("guarantee", "guaranteed", "guarantees", "risk-free"),
    # The same ideas in Greek.
    *("διακομιστής", "διακομιστή", "βάση δεδομένων", "κρυφή μνήμη", "παράμετρος"),
    *("παράμετροι", "παραμέτρους", "αποθετήριο", "εγγυημένο", "εγγυημένα", "εγγυάται"),
)

#: Things that are never prose: each with what to write instead.
BANNED_SHAPES: tuple[tuple[str, str], ...] = (
    (r"[—–;·`]", "a dash, semicolon or code mark, write a short sentence instead"),
    (r"#\d+", "a pull request number"),
    (r"\w_\w", "a settings or field name"),
    (r"\b[\w/-]+\.(?:ts|py|md|toml|json|sql|html|yml|csv)\b", "a file name"),
    (r"(?:https?:|www\.)", "a web address, use the link field"),
    (r"[\U0001F300-\U0001FAFF☀-➿]", "an emoji"),
    (r"!", "an exclamation mark"),
)

_WORD = re.compile(
    r"(?<!\w)(" + "|".join(re.escape(w) for w in sorted(BANNED_WORDS, key=len, reverse=True)) + r")"
    r"(?!\w)",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"[.?](?=\s|$)")


def text_problems(text: str) -> list[str]:
    """What is wrong with the words of one text."""
    out = [f'"{found}" is a technical word' for found in _WORD.findall(text)]
    out += [f"has {what}" for shape, what in BANNED_SHAPES if re.search(shape, text)]
    return out


def menu_paths(source: str | None = None) -> frozenset[str]:
    """Every page address in the console's menu (``nav-items.ts``)."""
    if source is None:
        source = NAV_ITEMS.read_text(encoding="utf-8")
    return frozenset(re.findall(r"\bpath: '(/[^']*)'", source))


def releases(source: str | None = None) -> dict[str, str]:
    """Each released version and its day, from the changelog headings."""
    if source is None:
        source = CHANGELOG.read_text(encoding="utf-8")
    return dict(re.findall(r"^## \[(\d+\.\d+\.\d+)\] - (\d{4}-\d{2}-\d{2})", source, re.MULTILINE))


def note_problems(
    note: Note, *, pages: frozenset[str] | None = None, versions: dict[str, str] | None = None
) -> list[str]:
    """Everything wrong with one note, as plain sentences."""
    pages = menu_paths() if pages is None else pages
    versions = releases() if versions is None else versions
    out: list[str] = []
    for lang in ("en", "el"):
        title, body = getattr(note.title, lang), getattr(note.body, lang)
        if len(title) > MAX_TITLE[lang]:
            out.append(f"{lang} title has {len(title)} characters, at most {MAX_TITLE[lang]}")
        if len(body) > MAX_BODY[lang]:
            out.append(f"{lang} body has {len(body)} characters, at most {MAX_BODY[lang]}")
        if title.endswith("."):
            out.append(f"{lang} title ends with a full stop")
        if not body.endswith((".", "?")):
            out.append(f"{lang} body does not end with a full stop")
        sentences = len(_SENTENCE_END.findall(body))
        if sentences > MAX_SENTENCES:
            out.append(f"{lang} body has {sentences} sentences, at most {MAX_SENTENCES}")
        out += [f"{lang} title: {p}" for p in text_problems(title)]
        out += [f"{lang} body: {p}" for p in text_problems(body)]
    for part, text in (("title", note.title), ("body", note.body)):
        if not re.search(r"[α-ωά-ώ]", text.el):
            out.append(f"el {part} is not in Greek")
    if note.link is not None and note.link not in pages:
        out.append(f"link {note.link} is not a page in the menu ({NAV_ITEMS.name})")
    if note.version is not None and versions.get(note.version) != note.date.isoformat():
        out.append(f"version {note.version} was not released on {note.date} ({CHANGELOG.name})")
    return out


def needs_note(paths: Iterable[str]) -> list[str]:
    """The changed console files a person might notice, or nothing when the
    change already brings a note."""
    changed = list(paths)
    if any(p.startswith(NOTES) and p.endswith(".toml") for p in changed):
        return []
    return [
        p
        for p in changed
        if p.startswith(("web/src/app/", "web/src/styles"))
        and not p.startswith("web/src/app/api/generated/")
        and not p.endswith(".spec.ts")
    ]


def check() -> int:
    from stonks.whats_new import NOTES_DIR, read_note

    failed = 0
    files = sorted(NOTES_DIR.iterdir())
    for path in files:
        try:
            problems = note_problems(read_note(path))
        except ValueError as exc:
            problems = [str(exc)]
        for problem in problems:
            print(f"{path.name}: {problem}")
        failed += bool(problems)
    print(f"{len(files)} notes, {failed} with problems")
    return 1 if failed else 0


def remind(files: Path) -> int:
    try:
        lines = files.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        print(f"no list of changed files, nothing to say ({type(exc).__name__})")
        return 0
    # "M<TAB>path" per line, a rename names both paths.
    found = needs_note(p for line in lines for p in line.split("\t")[1:])
    if found:
        print(
            "::warning title=No What's new note::"
            f"{len(found)} console files changed and no note did. If people will notice the"
            f" change, add one file in {NOTES} (CONTRIBUTING.md, Tell people what changed)."
            " If not, ignore this."
        )
    else:
        print("no What's new note needed, or one is there")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("action", nargs="?", choices=("check", "remind"), default="check")
    parser.add_argument("--files", type=Path, help="changed files, one status<TAB>path per line")
    args = parser.parse_args(argv)
    if args.action == "remind":
        if args.files is None:
            parser.error("remind needs --files")
        return remind(args.files)
    return check()


if __name__ == "__main__":
    sys.exit(main())
