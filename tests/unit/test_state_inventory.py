"""The state inventory in docs/states.md covers every page and names real
tests (REQ-UX-STATE-1)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "states.md"
PAGES = ROOT / "web" / "src" / "app" / "pages"
GAP = "**No test yet**"
#: States without a test. Only ever lowered.
MOST_GAPS = 44

#: Pages that are themselves a state.
_STATE_PAGES = {"no-access.page", "not-found.page"}
_LOADED = re.compile(r"import\(\s*'(\.{1,2}/[^']+\.page)'\s*\)")
_QUOTED = re.compile(r'^"((?:[^"\\]|\\.)*)"$')


def _rows() -> list[list[str]]:
    lines = DOC.read_text(encoding="utf-8").splitlines()
    return [
        [c.strip() for c in line.strip("|").split(" | ")]
        for line in lines
        if line.startswith("| `/")
    ]


def _routed() -> set[str]:
    found = set()
    for routes in [ROOT / "web/src/app/app.routes.ts", *PAGES.rglob("*.routes.ts")]:
        for target in _LOADED.findall(routes.read_text(encoding="utf-8")):
            found.add((routes.parent / target).resolve().relative_to(PAGES).as_posix())
    return found - _STATE_PAGES


def test_every_page_has_a_row():
    assert {row[1].strip("`") for row in _rows()} == _routed()


def test_every_cell_is_filled_and_every_named_test_exists():
    wrong = []
    for address, name, *cells in _rows():
        assert len(cells) == 3, address
        spec = PAGES / f"{name.strip('`')}.spec.ts"
        text = spec.read_text(encoding="utf-8") if spec.is_file() else ""
        text = re.sub(r"\s+", " ", text).replace("\\'", "'").replace('\\"', '"')
        for cell in cells:
            quoted = _QUOTED.match(cell)
            if not cell or (quoted and quoted[1].replace('\\"', '"') not in text):
                wrong.append(f"{address}: {cell}")
            if cell.startswith("`") and not list(ROOT.glob(f"tests/e2e/{cell.strip('`')}")) + list(
                PAGES.rglob(cell.strip("`"))
            ):
                wrong.append(f"{address}: {cell}")
    assert wrong == []


def test_the_gaps_only_shrink():
    gaps = sum(cell == GAP for row in _rows() for cell in row)
    assert gaps <= MOST_GAPS, "a new page needs a test for each of its states"
    assert gaps == MOST_GAPS, f"lower MOST_GAPS to {gaps}"
