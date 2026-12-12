"""Every paged SQL read sorts deterministically, ending in a unique key, so
offset paging never repeats or skips rows with equal sort keys
(REQ-API-LIST-9).

The test reads every ``LIMIT ? OFFSET ?`` query in ``src/stonks`` and
checks the last ``ORDER BY`` term: an ``id`` or ``rowid`` column, a
:class:`~stonks.app.pagination.Keyset` that ends in one, or a composite key
named below with the table key that makes it unique.
"""

from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "stonks"

#: Sorts that end in a composite unique key instead of an id: the file, the
#: ORDER BY text as written, and the key that makes it unique.
COMPOSITE_KEYS: dict[tuple[str, str], str] = {
    (
        "production/decisions.py",
        "as_of DESC, tick_id DESC, ticker",
    ): "trade_decisions PRIMARY KEY (tick_id, portfolio_id, ticker), one portfolio per read",
    (
        "universes/store.py",
        "COALESCE(end_date, start_date) DESC, ticker, start_date DESC",
    ): "universe_membership PRIMARY KEY (universe_id, ticker, start_date), one universe per read",
    (
        "app/market.py",
        "{order}",
    ): "every sort ends in ticker, interval: one row per series",
    (
        "app/market.py",
        "{rank_sql}coalesce(is_delisted, false), id",
    ): "instruments.id is the primary key",
}

_ID_TAIL = re.compile(r"^(\w+\.)?(id|rowid)(\s+(ASC|DESC))?$", re.I)
_KEYSET = re.compile(r"^\{(\w+)\.order_by\}$")


def _paged_sorts() -> list[tuple[str, str]]:
    """``(file, ORDER BY text)`` of every ``LIMIT ? OFFSET ?`` query."""
    found: list[tuple[str, str]] = []
    for path in sorted(SRC.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"LIMIT \? OFFSET \?", text):
            head = text[max(0, match.start() - 600) : match.start()]
            at = head.rfind("ORDER BY")
            assert at >= 0, f"{path}: a paged query with no ORDER BY"
            raw = head[at + len("ORDER BY") :]
            # Join the pieces of a string split over lines.
            sort = re.sub(r'"\s*\n\s*f?"', "", raw)
            sort = re.sub(r"\s+", " ", sort).strip().strip('"').strip()
            found.append((path.relative_to(SRC).as_posix(), sort))
    return found


def _keyset_tail(rel: str, name: str) -> str | None:
    text = (SRC / rel).read_text(encoding="utf-8")
    match = re.search(rf"{name} = Keyset\(([^)]*)\)", text)
    if not match:
        return None
    return match.group(1).split(",")[-1].strip().strip('"')


def test_the_scan_finds_the_paged_queries():
    sorts = _paged_sorts()
    assert len(sorts) >= 20
    assert ("app/orders.py", "{_ORDER_KEYS.order_by}") in sorts


def test_every_paged_sort_ends_in_a_unique_key():
    loose = []
    for rel, sort in _paged_sorts():
        if (rel, sort) in COMPOSITE_KEYS:
            continue
        keyset = _KEYSET.match(sort)
        if keyset:
            tail = _keyset_tail(rel, keyset.group(1))
            if tail is not None and _ID_TAIL.match(tail):
                continue
            loose.append((rel, sort))
            continue
        last = sort.split(",")[-1].strip()
        if not _ID_TAIL.match(last):
            loose.append((rel, sort))
    assert loose == [], "end the ORDER BY in a unique key (id) or name the key in COMPOSITE_KEYS"


def test_the_composite_list_is_not_stale():
    assert set(COMPOSITE_KEYS) <= set(_paged_sorts())
