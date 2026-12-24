"""Check the plan for losing EODHD (REQ-DATA-LOSS-1).

``docs/vendor-loss.md`` lists every dataset that comes from EODHD. This check
fails when a backfill phase or a call of the EODHD source has no row there, or
a row names one that is gone. CI runs it (lint). A release also needs a review
within the last year.

    python -m tools.vendor_loss_check
    python -m tools.vendor_loss_check --release
"""

from __future__ import annotations

import argparse
import ast
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PAGE = REPO / "docs" / "vendor-loss.md"
INGEST = Path("src/stonks/ingest")
MAX_AGE_DAYS = 365

_REVIEWED = re.compile(r"^Last reviewed: (\d{4}-\d{2}-\d{2})$", re.M)
_CODE = re.compile(r"`([^`]+)`")
_CALL = re.compile(r"(fetch|list)_\w+")


def phases(root: Path) -> set[str]:
    """Every backfill phase, by its module's name."""
    folder = root / INGEST / "backfill" / "phases"
    return {p.stem for p in folder.glob("*.py") if not p.stem.startswith("_")}


def calls(root: Path) -> set[str]:
    """Every dataset call of the EODHD source (``fetch_*`` and ``list_*``)."""
    tree = ast.parse((root / INGEST / "sources" / "eodhd.py").read_text(encoding="utf-8"))
    [source] = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "EodhdDataSource"]
    return {
        n.name for n in source.body if isinstance(n, ast.FunctionDef) and _CALL.fullmatch(n.name)
    }


def _named(text: str) -> tuple[set[str], set[str]]:
    """The phases and the calls the page's tables name."""
    found_phases: set[str] = set()
    found_calls: set[str] = set()
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not line.startswith("|"):
            continue
        if len(cells) == 6:
            found_phases |= set(_CODE.findall(cells[1]))
            found_calls |= set(_CODE.findall(cells[2]))
        elif len(cells) == 2:
            found_phases |= set(_CODE.findall(cells[0]))
    return found_phases, found_calls


def check(text: str, root: Path, *, today: date | None = None) -> list[str]:
    """The problems of the page. ``today``: also check the review's age."""
    problems = []
    for what, known, named in zip(
        ("backfill phase", "EODHD call"), (phases(root), calls(root)), _named(text), strict=True
    ):
        problems += [f"{what} {n} has no row" for n in sorted(known - named)]
        problems += [f"{what} {n} is gone from the code" for n in sorted(named - known)]
    reviewed = _REVIEWED.search(text)
    if reviewed is None:
        problems.append("no 'Last reviewed: YYYY-MM-DD' line")
    elif today is not None:
        day = date.fromisoformat(reviewed[1])
        if (today - day).days > MAX_AGE_DAYS:
            problems.append(f"last reviewed on {day}: read it again and set the date")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check docs/vendor-loss.md.")
    parser.add_argument("--release", action="store_true", help="also need a review this year")
    args = parser.parse_args(argv)
    today = datetime.now(UTC).date() if args.release else None
    problems = check(PAGE.read_text(encoding="utf-8"), REPO, today=today)
    for problem in problems:
        print(f"docs/vendor-loss.md: {problem}")
    if not problems:
        print("docs/vendor-loss.md: every EODHD dataset has a row")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
