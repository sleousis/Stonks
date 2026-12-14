"""The traceability tables of docs/strategies/investments-swing.md: every
playbook rule id once, next to code that exists or a reason (REQ-STRAT-CAT-17)."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from stonks.strategies.examples.investments_swing import InvestmentsSwing

ROOT = Path(__file__).resolve().parents[2]
DOC = (ROOT / "docs" / "strategies" / "investments-swing.md").read_text(encoding="utf-8")
EXAMPLES = ROOT / "src" / "stonks" / "strategies" / "examples"
RULE = re.compile(r"\bR-\d+-\d+\b")
TABLES = DOC.split("## Traceability", 1)[1]
ROWS = [line for line in TABLES.splitlines() if line.startswith("|")]


def test_every_rule_id_is_listed_once_and_the_count_is_right():
    listed = Counter(i for row in ROWS for i in RULE.findall(row))
    assert [i for i, n in listed.items() if n > 1] == []
    stated = re.search(r"Count check: (\d+) distinct ids", TABLES)
    assert stated and int(stated.group(1)) == len(listed)


def test_no_rule_waits_for_code():
    assert not re.search(r"not built yet", TABLES, re.IGNORECASE)


def test_every_rule_the_code_cites_is_listed():
    listed = set(RULE.findall("\n".join(ROWS)))
    files = [*EXAMPLES.rglob("*swing*.py"), *(EXAMPLES / "_swing_setups").glob("*.py")]
    cited = {i for f in files for i in RULE.findall(f.read_text(encoding="utf-8"))}
    assert cited and sorted(cited - listed) == []


def test_every_named_module_exists_and_every_module_is_named():
    where = {
        "S": EXAMPLES / "_swing_setups",
        "C": EXAMPLES,
        "F": ROOT / "src" / "stonks" / "features",
    }
    cells = [row.split("|")[1] for row in ROWS]
    named = {
        where[short] / name
        for cell in cells
        for short, name in re.findall(r"`([SCF])/(\w+\.py)`", cell)
    }
    assert named and [str(p) for p in named if not p.is_file()] == []
    setups = {p for p in where["S"].glob("*.py") if not p.name.startswith("_")}
    assert sorted(p.name for p in setups - named) == []


def test_the_parameter_table_lists_every_parameter():
    table = DOC.split("## Parameters", 1)[1].split("## Traceability", 1)[0]
    listed = set(re.findall(r"^\| `(\w+)` \|", table, re.MULTILINE))
    assert {s.name for s in InvestmentsSwing.parameter_spec()} - listed == set()
