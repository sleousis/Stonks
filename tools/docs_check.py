"""Check the writing rules of the docs, and the wiki before a release
(REQ-QUAL-MAINT-7, REQ-API-DOCS-5, REQ-API-DOCS-8).

    uv run python -m tools.docs_check                 # the docs in this repo
    uv run python -m tools.docs_check --wiki FOLDER   # a checkout of the wiki

In the repo it reads every Markdown page git tracks and the docs site, the
generated pages included, and fails on an em dash, and on a page under
``docs/`` without exactly one top heading (one topic per page).

On the wiki it checks what drifts between releases: em dashes, ``stonks``
commands the CLI does not have, API routes the contract does not have, links
to wiki pages or repo files that are gone, and glossary words the console
explains but the wiki does not. It cannot tell whether a sentence is still
true, so the release checklist in CONTRIBUTING.md also asks for a read.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools import cli_snippets

ROOT = Path(__file__).resolve().parents[1]

#: Files another project wrote, kept as they came.
VENDORED: tuple[str, ...] = (".claude/skills/",)

#: The character and its two HTML spellings.
EM_DASH = re.compile("\N{EM DASH}|&mdash;|&#(?:8212|x2014);", re.IGNORECASE)

CONTRACT = Path("web/openapi.json")
#: The console's glossary, the source of the words the wiki explains.
GLOSSARY_SOURCES: tuple[Path, ...] = (
    Path("web/src/app/core/help/glossary.ts"),
    Path("web/src/app/core/help/research-glossary.ts"),
)
#: Wiki pages the Docs workflow writes. Their source is checked here instead.
SYNCED: frozenset[str] = frozenset({"API-Reference.md", "MCP-Tools.md"})
GLOSSARY_PAGE = "Glossary.md"

_FENCE = re.compile(r"^\s*(```|~~~)")
_TERM = re.compile(r"\bterm:\s*msg\(\s*(?:'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\")")
_LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)")
_REPO_LINK = re.compile(r"^https://github\.com/sleousis/Stonks/(?:blob|tree)/main/([^#?]+)")
_ROUTE = re.compile(r"(?<![\w/.])/api/[\w{}/.<>-]*")


@dataclass(frozen=True)
class Problem:
    path: str
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.message}"


def em_dashes(text: str, path: str) -> list[Problem]:
    return [
        Problem(path, number, "em dash: use a comma, a colon or a new sentence")
        for number, line in enumerate(text.splitlines(), start=1)
        if EM_DASH.search(line)
    ]


def _prose(text: str) -> list[tuple[int, str]]:
    """The numbered lines outside fenced blocks."""
    out: list[tuple[int, str]] = []
    in_fence = False
    for number, line in enumerate(text.splitlines(), start=1):
        if _FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence:
            out.append((number, line))
    return out


def top_headings(text: str, path: str) -> list[Problem]:
    """One topic per page: exactly one ``#`` heading."""
    lines = [number for number, line in _prose(text) if line.startswith("# ")]
    if not lines:
        return [Problem(path, 1, "no top heading: start the page with `# Its topic`")]
    return [
        Problem(path, number, "second top heading: one topic per page, use `##` or a new page")
        for number in lines[1:]
    ]


def doc_paths(root: Path = ROOT) -> list[str]:
    """Every doc git tracks or would add, as repo-relative paths."""
    listed = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard", "--", "*.md", "docs/site/*.html"],
        cwd=root,
        capture_output=True,
        check=True,
        encoding="utf-8",
    ).stdout.splitlines()
    return sorted(p for p in listed if not p.startswith(VENDORED) and (root / p).is_file())


def check_repo(root: Path = ROOT) -> list[Problem]:
    problems: list[Problem] = []
    for path in doc_paths(root):
        text = (root / path).read_text(encoding="utf-8")
        problems += em_dashes(text, path)
        if path.startswith("docs/") and path.endswith(".md"):
            problems += top_headings(text, path)
    return problems


def glossary_terms(sources: Iterable[str]) -> list[str]:
    """The words of the console's glossary, in order."""
    terms: list[str] = []
    for source in sources:
        for single, double in _TERM.findall(source):
            terms.append(re.sub(r"\\(.)", r"\1", single or double))
    return terms


def _explained(term: str, page: str) -> bool:
    """``Value at risk (VaR)`` counts as explained by either name."""
    names = [n.strip() for n in re.split(r"[()]", term) if n.strip()]
    return any(re.search(rf"(?<!\w){re.escape(n.lower())}(?!\w)", page) for n in names)


def _route_known(route: str, paths: Iterable[str]) -> bool:
    """A route, with any names for its variables, or a prefix of one."""
    parts = [p for p in route.rstrip("/.").split("/") if p]
    for path in paths:
        known = [p for p in path.split("/") if p]
        if len(parts) <= len(known) and all(
            a == b or b.startswith("{") for a, b in zip(parts, known, strict=False)
        ):
            return True
    return False


def check_wiki(wiki: Path, root: Path = ROOT, command: Any = None) -> list[Problem]:
    """What is out of date on a checkout of the wiki."""
    pages = {p.name: p.read_text(encoding="utf-8") for p in sorted(wiki.glob("*.md"))}
    if GLOSSARY_PAGE not in pages:
        return [Problem(GLOSSARY_PAGE, 1, f"not found in {wiki}: is this a wiki checkout?")]
    routes = json.loads((root / CONTRACT).read_text(encoding="utf-8"))["paths"]
    command = command or cli_snippets.stonks_command()
    problems: list[Problem] = []
    for name, text in pages.items():
        if name in SYNCED:
            continue
        problems += em_dashes(text, name)
        for snippet in cli_snippets.extract(text, name):
            problems += [
                Problem(name, snippet.line, p.message) for p in cli_snippets.check(snippet, command)
            ]
        for number, line in enumerate(text.splitlines(), start=1):
            for route in _ROUTE.findall(line):
                if not _route_known(route, routes):
                    problems.append(Problem(name, number, f"no route `{route}` in the API"))
            for target in _LINK.findall(line):
                repo = _REPO_LINK.match(target)
                if repo and not (root / repo[1]).exists():
                    problems.append(Problem(name, number, f"`{repo[1]}` is not in the repo"))
                page = target.split("#", 1)[0]
                if page and "/" not in page and ":" not in page and f"{page}.md" not in pages:
                    problems.append(Problem(name, number, f"no wiki page `{page}`"))
    words = pages[GLOSSARY_PAGE].lower()
    terms = glossary_terms((root / s).read_text(encoding="utf-8") for s in GLOSSARY_SOURCES)
    problems += [
        Problem(GLOSSARY_PAGE, 1, f"the console explains `{term}`, this page does not")
        for term in dict.fromkeys(terms)
        if not _explained(term, words)
    ]
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.docs_check")
    parser.add_argument("--wiki", type=Path, help="check a checkout of the GitHub wiki instead")
    args = parser.parse_args(argv)
    problems = check_wiki(args.wiki) if args.wiki else check_repo()
    for problem in problems:
        print(problem)
    what = "wiki" if args.wiki else "docs"
    if problems:
        print(f"{len(problems)} problem(s) in the {what}.")
        return 1
    print(f"The {what} pass.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
