"""Every table on a page keeps its sort, page, search and filters in the
address, so Back and a copied link open the same view (REQ-UX-NAV-12)."""

from __future__ import annotations

import re
from pathlib import Path

PAGES = Path(__file__).resolve().parents[2] / "web" / "src" / "app" / "pages"
TABLE = re.compile(r"""<app-data-table(?:\s+[^\s=>/]+(?:="[^"]*")?)*\s*/?>""")

#: Tables that are not a view someone returns to or shares, with the reason.
NOT_A_VIEW = {
    "connections/statement-import.page.ts": "the rows of a file that was just picked",
    "demo/demo.page.ts": "sample rows on the signed-out demo",
    "lab/factors/factor-sources.ts": "opens inside one row of another table",
    "lab/factors/tearsheet-result.ts": "a few fixed rows, repeated per group",
    "lab/rankings/score-parts.ts": "opens inside one row of another table",
    "strategies/views/review-table.ts": "drawn several times on one page",
    "trades/execution-quality.ts": "drawn once per month",
    "going-live/live-preview-panel.html": "a preview made on request",
}


def _tables() -> list[tuple[str, str]]:
    out = []
    for path in sorted([*PAGES.rglob("*.ts"), *PAGES.rglob("*.html")]):
        if path.name.endswith(".spec.ts"):
            continue
        for tag in TABLE.findall(path.read_text(encoding="utf-8")):
            out.append((path.relative_to(PAGES).as_posix(), tag))
    return out


def test_the_scan_finds_the_tables():
    assert len(_tables()) > 60


def test_every_table_keeps_its_view_in_the_address():
    """A client table names its `urlKey`. A server-paged one gets its rows by
    `(pageChange)` and its page keeps the offset with `queryPage`."""
    missing = []
    for path, tag in _tables():
        if path in NOT_A_VIEW or "urlKey=" in tag:
            continue
        source = (PAGES / path).with_suffix(".ts").read_text(encoding="utf-8")
        if "(pageChange)=" in tag and ("queryPage(" in source or "pageChange.emit" in tag):
            continue
        missing.append(path)
    assert missing == []


def test_the_exceptions_are_still_there():
    seen = {path for path, _ in _tables()}
    assert set(NOT_A_VIEW) <= seen
