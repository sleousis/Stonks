"""Check the OWASP ASVS 5.0 level 2 checklist (REQ-QUAL-SEC-1).

``docs/security-asvs.md`` has one row per level 1 and level 2 item of ASVS
5.0.0: ``met`` with the code or test that proves it, ``n/a`` with the reason,
or ``gap`` with what is missing. This check fails when an item has no row or
two, has the wrong level, or cites a file that is gone. CI runs it (lint).

    uv run python -m tools.asvs_check
    uv run python -m tools.asvs_check --release 1.2.0   # the page was reviewed for it
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PAGE = REPO / "docs" / "security-asvs.md"
STATUSES = ("met", "n/a", "gap")

# Item numbers of ASVS 5.0.0 by level, as section:items.
_LEVEL_1 = """
1.2:1,2,3,4,5 1.3:1,2 1.5:1 2.1:1 2.2:1,2 2.3:1 3.2:1,2 3.3:1 3.4:1,2 3.5:1,2,3 4.1:1 4.4:1
5.2:1,2 5.3:1,2 6.1:1 6.2:1,2,3,4,5,6,7,8 6.3:1,2 6.4:1,2 7.2:1,2,3,4 7.4:1,2 8.1:1 8.2:1,2
8.3:1 9.1:1,2,3 9.2:1 10.4:1,2,3,4,5 11.3:1,2 11.4:1 12.1:1 12.2:1,2 13.4:1 14.2:1 14.3:1
15.1:1 15.2:1 15.3:1
"""
_LEVEL_2 = """
1.1:1,2 1.2:6,7,8,9 1.3:3,4,5,6,7,8,9,10,11 1.4:1,2,3 1.5:2 2.1:2,3 2.2:3 2.3:2,3,4 2.4:1
3.3:2,3,4 3.4:3,4,5,6 3.5:4,5 3.7:1,2 4.1:2,3 4.2:1 4.3:1,2 4.4:2,3,4 5.1:1 5.2:3 5.4:1,2,3
6.1:2,3 6.2:9,10,11,12 6.3:3,4 6.4:3,4 6.5:1,2,3,4,5 6.6:1,2,3 6.8:1,2,3,4 7.1:1,2,3
7.3:1,2 7.4:3,4,5 7.5:1,2 7.6:1,2 8.1:2 8.2:3 8.4:1 9.2:2,3,4 10.1:1,2 10.2:1,2
10.3:1,2,3,4 10.4:6,7,8,9,10,11 10.5:1,2,3,4,5 10.6:1,2 10.7:1,2,3 11.1:1,2 11.2:1,2,3
11.3:3 11.4:2,3,4 11.5:1 11.6:1 12.1:2,3 12.3:1,2,3,4 13.1:1 13.2:1,2,3,4,5 13.3:1,2
13.4:2,3,4,5 14.1:1,2 14.2:2,3,4 14.3:2,3 15.1:2,3 15.2:2,3 15.3:2,3,4,5,6,7 16.1:1
16.2:1,2,3,4,5 16.3:1,2,3,4 16.4:1,2,3 16.5:1,2,3 17.1:1 17.2:1,2,3,4 17.3:1,2
"""


def _items() -> dict[str, int]:
    found: dict[str, int] = {}
    for level, text in ((1, _LEVEL_1), (2, _LEVEL_2)):
        for group in text.split():
            section, numbers = group.split(":")
            found.update({f"{section}.{n}": level for n in numbers.split(",")})
    return dict(sorted(found.items(), key=lambda kv: [int(p) for p in kv[0].split(".")]))


ITEMS = _items()
_ROW = re.compile(r"^\|\s*(\d+\.\d+\.\d+)\s*\|.*\|\s*$")
# "for release X": reviewed before X shipped. "after release X": main since then.
_REVIEW = re.compile(
    r"^Last review: (for|after) release (\d+\.\d+\.\d+) on \d{4}-\d{2}-\d{2}\b", re.M
)
_PATH = re.compile(r"`([^`\s]+)`")


def _row_problem(item: str, cells: list[str], root: Path) -> str | None:
    if len(cells) != 5:
        return f"{item}: a row needs five cells (item, level, question, status, evidence)"
    _, level, _, status, evidence = cells
    if level != f"L{ITEMS[item]}":
        return f"{item}: is level {ITEMS[item]}, the row says {level}"
    if status not in STATUSES:
        return f"{item}: status {status!r} is not one of {', '.join(STATUSES)}"
    if not evidence:
        return f"{item}: {status} says nothing about why"
    paths = [p for p in _PATH.findall(evidence) if "/" in p or "." in p or (root / p).is_file()]
    if status == "met":
        if not paths:
            return f"{item}: met names no code or test"
        gone = [p for p in paths if not (root / p).exists()]
        if gone:
            return f"{item}: no such file: {', '.join(gone)}"
    return None


def check(text: str, root: Path, *, release: str | None = None) -> list[str]:
    """What is wrong with the checklist, one sentence each."""
    problems: list[str] = []
    seen: set[str] = set()
    for line in text.splitlines():
        match = _ROW.match(line)
        if match is None:
            continue
        item = match[1]
        if item not in ITEMS:
            problems.append(f"{item}: not a level 1 or 2 item of ASVS 5.0.0")
            continue
        if item in seen:
            problems.append(f"{item}: listed twice")
            continue
        seen.add(item)
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        problem = _row_problem(item, cells, root)
        if problem:
            problems.append(problem)
    problems += [f"{item}: has no row" for item in ITEMS if item not in seen]
    review = _REVIEW.search(text)
    if review is None:
        problems.append('no line "Last review: for release X.Y.Z on YYYY-MM-DD"')
    elif release is not None and review.groups() != ("for", release):
        last = f"{review[1]} {review[2]}"
        problems.append(f"last reviewed {last}, review the page again for {release}")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    parser.add_argument("--release", help="the version about to ship; the page must name it")
    args = parser.parse_args(argv)
    if not PAGE.is_file():
        print(f"{PAGE.name} is missing")
        return 1
    text = PAGE.read_text(encoding="utf-8")
    problems = check(text, REPO, release=args.release)
    for problem in problems:
        print(problem)
    print(f"asvs check: {len(ITEMS)} items, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
