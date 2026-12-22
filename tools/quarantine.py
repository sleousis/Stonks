"""Flaky tests in quarantine (REQ-QUAL-TEST-11, docs/testing.md "Flaky tests").

A test that fails and then passes on the same code is flaky. Within a day
of its first flaky run it goes into ``tests/quarantine.toml`` with an issue:

    [[test]]
    id = "tests/unit/test_example.py::test_something"
    issue = "https://github.com/OWNER/REPO/issues/123"
    first_flaky = 2026-12-14
    quarantined = 2026-12-15
    reason = "Times out on a busy runner"

The root conftest marks every quarantined test ``xfail`` (not strict): it
still runs, so its issue keeps getting data, but it cannot fail a run. The
entry and its issue go when the fix lands.

    python3 -m tools.quarantine check             # CI lint: every entry is complete
    python3 -m tools.quarantine check --release   # a release: the list is empty

Standard library only, so CI can run it with ``python3``.
"""

from __future__ import annotations

import argparse
import re
import tomllib
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

#: The quarantine list, relative to the repo root.
QUARANTINE_FILE = Path("tests") / "quarantine.toml"

#: Days allowed between a test's first flaky run and its quarantine.
MAX_DAYS = 1

_ISSUE = re.compile(r"^(#\d+|https://github\.com/[\w.-]+/[\w.-]+/issues/\d+)$")


@dataclass(frozen=True)
class Entry:
    id: str
    issue: str
    first_flaky: date | None
    quarantined: date | None
    reason: str

    def covers(self, nodeid: str) -> bool:
        """The test itself, or one of its parametrized cases."""
        return nodeid == self.id or nodeid.startswith(self.id + "[")


def _date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def load(path: Path) -> list[Entry]:
    """The entries in ``path``, or none when the file is missing."""
    if not path.is_file():
        return []
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return [
        Entry(
            id=str(raw.get("id", "")).strip(),
            issue=str(raw.get("issue", "")).strip(),
            first_flaky=_date(raw.get("first_flaky")),
            quarantined=_date(raw.get("quarantined")),
            reason=str(raw.get("reason", "")).strip(),
        )
        for raw in data.get("test", [])
    ]


def problems(entries: list[Entry], root: Path) -> list[str]:
    """Every way the entries break the rule, as sentences."""
    found: list[str] = []
    counts = Counter(e.id for e in entries)
    for name in sorted(n for n, c in counts.items() if c > 1):
        found.append(f"{name}: listed twice")
    for e in entries:
        name = e.id or "(an entry with no id)"
        if "::" not in e.id:
            found.append(f"{name}: the id must be a pytest node id, file::test")
        elif not (root / e.id.split("::", 1)[0]).is_file():
            found.append(f"{name}: the file {e.id.split('::', 1)[0]} does not exist")
        if not _ISSUE.match(e.issue):
            found.append(f"{name}: the issue must be an issue link or #number")
        if not e.reason:
            found.append(f"{name}: say why it is flaky in reason")
        if e.first_flaky is None or e.quarantined is None:
            found.append(f"{name}: first_flaky and quarantined must be dates (YYYY-MM-DD)")
        elif (e.quarantined - e.first_flaky).days > MAX_DAYS:
            found.append(f"{name}: not quarantined within a day of its first flaky run")
    return found


def mark_items(items: Iterable[Any], entries: list[Entry]) -> int:
    """Mark each collected test an entry covers ``xfail`` (not strict); how many."""
    if not entries:
        return 0
    import pytest

    marked = 0
    for item in items:
        entry = next((e for e in entries if e.covers(item.nodeid)), None)
        if entry is not None:
            reason = f"quarantined flaky test, see {entry.issue}"
            item.add_marker(pytest.mark.xfail(reason=reason, strict=False))
            marked += 1
    return marked


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="check the quarantine list")
    check.add_argument("--release", action="store_true", help="the list must be empty")
    check.add_argument("--file", type=Path)
    check.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    path = args.file if args.file is not None else args.root / QUARANTINE_FILE
    entries = load(path)
    found = problems(entries, args.root)
    for problem in found:
        print(f"::error::{problem}")
    if args.release and entries:
        print("::error::A release needs an empty flaky test quarantine. Still listed:")
        for e in entries:
            print(f"  {e.id} ({e.issue})")
        return 1
    if found:
        return 1
    print(f"{len(entries)} quarantined flaky test(s), every entry complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
