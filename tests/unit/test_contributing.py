"""The checklist keeps its rule on stall and crash fixes (REQ-QUAL-RES-9),
and the tools it names exist."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _checklist() -> str:
    text = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    return text.split("## Before you open a pull request")[1].split("\n## ")[0]


def test_a_stall_or_crash_fix_must_ship_with_its_test():
    [item] = [x for x in _checklist().splitlines() if x.startswith("- **A stall or crash fix")]
    assert "ships with its test" in item and "the app still serves" in item
    assert "tests/faults/harness.py" in item


def test_the_files_the_checklist_names_exist():
    named = set(re.findall(r"`((?:src|tests)/[\w/]+\.py)`", _checklist()))
    assert named
    assert [p for p in sorted(named) if not (ROOT / p).is_file()] == []


def test_every_fault_is_in_the_testing_guide():
    from tests.faults.harness import Faults

    guide = (ROOT / "docs" / "testing.md").read_text(encoding="utf-8")
    faults = [n for n in vars(Faults) if not n.startswith("_")]
    assert [n for n in faults if f"`{n}(" not in guide] == []
