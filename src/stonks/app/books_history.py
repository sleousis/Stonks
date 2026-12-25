"""A portfolio's books history (REQ-BOOKS-AUD-1): every deposit and
withdrawal, correction, tax setting change, lot pick, statement import and
undo, with who did it, when, and the values before and after.

It reads ``audit_log``, which is append only (P41), so nothing here can be
changed afterwards. The portfolio's owner sees it, anyone else gets a 404.
The admin's full log is :mod:`stonks.app.audit_log`.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

from stonks.app.context import AppContext
from stonks.app.pagination import Page
from stonks.app.serialize import UtcText

#: The audit actions that change a portfolio's books. Symbol matches of a
#: statement (``statement.map_symbol``) can touch several portfolios, named
#: in the row's details.
BOOK_ACTIONS = (
    "cash_flow.deposit",
    "cash_flow.withdrawal",
    "cash_flow.reversal",
    "tax_settings.update",
    "tax_lot_picks.set",
    "tax_year.rebuild",
    "statement.import",
    "statement.undo",
    "statement.map_symbol",
)


class BookChange(BaseModel):
    """One value of an entry."""

    field: str
    old: str | None = Field(
        description="The value before; null when there was none, or the entry predates the "
        "recording of old values."
    )
    new: str | None = Field(description="The value after; null when it was removed.")


class BooksEntryView(BaseModel):
    id: int
    at: UtcText = Field(description="When it happened, UTC.")
    actor_name: str = Field(description="Who did it, or the part of Stonks that did.")
    action: str = Field(description="For example cash_flow.reversal or tax_settings.update.")
    target_id: str | None = None
    changes: list[BookChange]


class BooksHistoryService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def list(self, portfolio_id: str, *, limit: int, offset: int) -> Page[BooksEntryView]:
        """One page, newest first. ``portfolio_id`` is already checked
        against the caller."""
        marks = ", ".join("?" for _ in BOOK_ACTIONS)
        where = (
            f" WHERE a.action IN ({marks}) AND (a.portfolio_id = ? OR"
            " (a.action = 'statement.map_symbol' AND EXISTS ("
            "SELECT 1 FROM json_each(a.details_json, '$.portfolios') j WHERE j.value = ?)))"
        )
        params = [*BOOK_ACTIONS, portfolio_id, portfolio_id]
        with self._ctx.state() as state:
            [count] = state.sql(f"SELECT COUNT(*) AS n FROM audit_log a{where}", params)
            rows = state.sql(
                "SELECT a.id, a.created_at, a.actor, a.action, a.target_id, a.details_json,"
                " u.display_name AS actor_name FROM audit_log a"
                f" LEFT JOIN users u ON a.actor = 'user:' || u.id{where}"
                " ORDER BY a.id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            )
        return Page[BooksEntryView](
            items=[
                BooksEntryView(
                    id=int(r["id"]),
                    at=r["created_at"],
                    actor_name=r["actor_name"] or r["actor"],
                    action=r["action"],
                    target_id=r["target_id"],
                    changes=changes_of(json.loads(r["details_json"] or "{}")),
                )
                for r in rows
            ],
            total=int(count["n"]),
            limit=limit,
            offset=offset,
        )


def changes_of(details: dict[str, Any]) -> list[BookChange]:
    """An audit row's details as before and after values. Rows with ``old``
    and ``new`` hold both sides, any other row says what was written."""
    if "new" not in details and "old" not in details:
        # the other portfolios of a symbol match are not this one's business
        return [
            BookChange(field=k, old=None, new=_text(v))
            for k, v in details.items()
            if k != "portfolios" and v is not None
        ]
    old, new = details.get("old"), details.get("new")
    if not isinstance(old, dict) and not isinstance(new, dict):
        return [BookChange(field="picks", old=_text(old), new=_text(new))]
    before: dict[str, Any] = old if isinstance(old, dict) else {}
    after: dict[str, Any] = new if isinstance(new, dict) else {}
    return [
        BookChange(field=k, old=_text(before.get(k)), new=_text(after.get(k)))
        for k in [*after, *(k for k in before if k not in after)]
    ]


def _text(value: Any) -> str | None:
    if value is None or value == [] or value == {}:
        return None
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return "; ".join(t for t in (_text(v) for v in value) if t)
    if isinstance(value, dict):
        return ", ".join(f"{k} {_text(v)}" for k, v in value.items() if v is not None)
    return str(value)
