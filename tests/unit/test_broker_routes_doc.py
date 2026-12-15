"""The broker routes page keeps its facts fresh (REQ-LEAD-BRK-6): each
checked fact has a date, and a date older than 180 days fails here."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

PAGE = Path(__file__).resolve().parents[2] / "docs" / "broker-routes.md"
MAX_AGE_DAYS = 180
FACTS = {
    "Official API",
    "Licence",
    "Fractions",
    "Paper account",
    "Resting stops",
    "Fees",
    "Smallest order",
}


def rows() -> list[list[str]]:
    out = []
    for line in PAGE.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 5 and cells[0] not in ("Route", "---"):
            out.append(cells)
    return out


def stale(table: list[list[str]], today: date) -> list[str]:
    old = []
    for route, fact, value, checked, _ in table:
        if checked == "Not checked":
            assert value == "Not checked" or fact == "Official API", f"{route} {fact}"
            continue
        if (today - date.fromisoformat(checked)).days > MAX_AGE_DAYS:
            old.append(f"{route}: {fact} (checked {checked})")
    return old


def test_no_checked_fact_is_older_than_180_days():
    old = stale(rows(), datetime.now(UTC).date())
    assert not old, "check these facts again on the broker's own pages: " + "; ".join(old)


def test_every_trading_route_lists_every_fact():
    table = rows()
    routes = {r[0] for r in table if r[1] in FACTS}
    for route in routes:
        listed = {r[1] for r in table if r[0] == route}
        assert listed >= FACTS, f"{route} misses {FACTS - listed}"


def test_an_old_date_fails():
    table = [["X", "Fees", "1 euro", "2026-01-01", ""]]
    assert stale(table, date(2026, 6, 30)) == []
    assert stale(table, date(2026, 7, 1)) == ["X: Fees (checked 2026-01-01)"]
