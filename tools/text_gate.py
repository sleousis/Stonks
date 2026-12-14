"""Check the words in the repository: dashes, old sign-up claims, principle numbers.

Three rules, each over the files git tracks:

- ``dash``: no em dash in the docs, the generated pages included
  (REQ-API-DOCS-8);
- ``private``: no page, doc or prompt says Stonks is private, invite-only or
  that only an admin makes accounts. Anyone who reaches it can sign up
  (REQ-QUAL-MAINT-6). Records of the past are exempt, see ``HISTORY``;
- ``principle``: every principle number cited exists in docs/principles.md,
  and a requirements file that cites OWNER-BAR says what it means
  (REQ-QUAL-LIFT-7).

Run ``uv run python -m tools.text_gate``. It prints ``file:line: [rule] ...``
for each problem and exits 1 when there is one. Standard library only.
"""

from __future__ import annotations

import argparse
import re
import subprocess
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

EM_DASH = "\N{EM DASH}"
TEXT_SUFFIXES = {
    *(".md", ".html", ".txt", ".json", ".toml", ".yml", ".yaml"),
    *(".py", ".ts", ".css", ".scss", ".mjs", ".sql", ".sh", ".svg"),
}

#: Files that record what was once true, or that name the phrases on purpose.
HISTORY = (
    "CHANGELOG.md",
    "docs/design/open-signup.md",  # quotes the copy it replaced
    "docs/requirements/",
    "docs/research/",
    "docs/review/",
    "docs/superpowers/",
    "tests/",
    "tools/text_gate.py",
)

PRIVATE_PHRASES = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\binvit(?:e|ation)[-\s]+only\b",
        r"\bby\s+invit(?:e|ation)\b(?!\s+link)",
        r"\binvited\s+(?:traders?|users?|people|persons?|friends)\b",
        r"\binvite\s+holders?\b",
        r"\bno\s+(?:public|open|self)[-\s]+(?:sign[-\s]?up|registration)\b",
        r"\bprivate\s+(?:group(?!\()|club|beta|platform|product|console|app|research|trading|service|system)\b",
        r"\badmins?\s+(?:creates?|makes?)\s+(?:every|each|all(?:\s+the)?)\s+(?:accounts?|users?)\b",
        r"\bonly\s+(?:an?\s+|the\s+)?admins?\s+(?:can\s+|may\s+)?(?:creates?|makes?|adds?)\s+(?:accounts?|users?|people)\b",
        r"\badmin[-\s]+created\s+only\b",
    )
)

#: "closed: only admins create accounts" explains one sign-up mode, which is
#: true. The mode's name stands just before such a sentence.
CLOSED_MODE = re.compile(r"\bclosed\b`*:\s+$", re.IGNORECASE)

PRINCIPLE_HEADING = re.compile(r"^\*\*P(\d+)\.", re.MULTILINE)
#: Two digits at most, so an option such as P190 or a percentile title is left
#: alone; P50 and P95 are percentiles wherever they appear.
PRINCIPLE_CITE = re.compile(r"(?<![\w.$-])P([1-9]\d?)(?![\w%]|\.[A-Za-z])")
PERCENTILES = {50, 90, 95, 99}
OWNER_BAR = "OWNER-BAR"
OWNER_BAR_MEANING = re.compile(r"OWNER-BAR(?::| in this file means| means| is )")


@dataclass(frozen=True)
class Problem:
    file: str
    line: int
    rule: str
    message: str

    def __str__(self) -> str:
        return f"{self.file}:{self.line}: [{self.rule}] {self.message}"


@dataclass(frozen=True)
class Source:
    file: str
    text: str

    def line_at(self, offset: int) -> int:
        return self.text.count("\n", 0, offset) + 1


def _is_doc(file: str) -> bool:
    return file.startswith("docs/") or (file.endswith(".md") and "/" not in file)


def check_dashes(sources: Iterable[Source], _root: Path) -> Iterator[Problem]:
    for source in sources:
        if not (_is_doc(source.file) or source.file.endswith(".md")):
            continue
        for number, line in enumerate(source.text.splitlines(), 1):
            if EM_DASH in line or "&mdash;" in line:
                yield Problem(
                    source.file, number, "dash", "em dash, use a comma, a colon or two sentences"
                )


def check_private(sources: Iterable[Source], _root: Path) -> Iterator[Problem]:
    for source in sources:
        if source.file.startswith(HISTORY) or source.file.endswith(".spec.ts"):
            continue
        for pattern in PRIVATE_PHRASES:
            for match in pattern.finditer(source.text):
                if CLOSED_MODE.search(source.text, max(0, match.start() - 160), match.start()):
                    continue
                phrase = " ".join(match.group().split())
                yield Problem(
                    source.file,
                    source.line_at(match.start()),
                    "private",
                    f'"{phrase}": Stonks is open, anyone who reaches it can create an account',
                )


def principle_numbers(root: Path) -> set[int]:
    text = (root / "docs" / "principles.md").read_text(encoding="utf-8")
    return {int(n) for n in PRINCIPLE_HEADING.findall(text)}


def check_principles(sources: Iterable[Source], root: Path) -> Iterator[Problem]:
    known = principle_numbers(root)
    for source in sources:
        if not (_is_doc(source.file) or source.file.startswith(("src/", "tests/", "tools/"))):
            continue
        if source.file.endswith(".json"):
            continue
        for match in PRINCIPLE_CITE.finditer(source.text):
            number = int(match.group(1))
            if number not in known and number not in PERCENTILES:
                yield Problem(
                    source.file,
                    source.line_at(match.start()),
                    "principle",
                    f"P{number} is not in docs/principles.md",
                )
        if (
            source.file.startswith("docs/requirements/")
            and OWNER_BAR in source.text
            and not OWNER_BAR_MEANING.search(source.text)
        ):
            yield Problem(
                source.file,
                source.line_at(source.text.index(OWNER_BAR)),
                "principle",
                "OWNER-BAR is cited but the file never says what it means",
            )


RULES: dict[str, Callable[[Iterable[Source], Path], Iterator[Problem]]] = {
    "dash": check_dashes,
    "private": check_private,
    "principle": check_principles,
}


def tracked_files(root: Path) -> list[str]:
    done = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True, encoding="utf-8"
    )
    return [name for name in done.stdout.split("\0") if name]


def load(root: Path, files: Iterable[str]) -> list[Source]:
    sources = []
    for file in files:
        path = root / file
        if path.suffix not in TEXT_SUFFIXES or not path.is_file():
            continue
        sources.append(Source(file, path.read_text(encoding="utf-8", errors="replace")))
    return sources


def check(root: Path, files: Iterable[str] | None = None) -> list[Problem]:
    sources = load(root, tracked_files(root) if files is None else files)
    problems = [p for rule in RULES.values() for p in rule(sources, root)]
    return sorted(problems, key=lambda p: (p.file, p.line, p.rule))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    problems = check(args.root)
    for problem in problems:
        print(problem)
    print(f"text gate: {len(problems)} problem(s) in {', '.join(RULES)}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
