"""Symbol change rows from the console (REQ-UNIV-IDX-9, REQ-DATA-GOV-3, P41).

An index history names a member by the ticker it had then. A symbol
change row says where that company's price history sits now
(``universes/member_keys.py``). Rows come from three places:

- ``bundled``: the curated seed shipped with Stonks
  (``universes/symbol_changes.py``). Read only here: change it in code.
- a vendor feed, stored in the lake's ``symbol_changes`` table.
- ``operator``: rows an admin adds here, with a reason.

Only admins list, add or remove rows. Every add and remove writes one
``audit_log`` row with the actor and the reason, so "who added it and
why" is the audit row (``added_by`` in the view) plus the row's note.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Self

import pandas as pd
from pydantic import BaseModel, Field, field_validator, model_validator

from stonks.accounts.audit import AuditLog
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.universes.symbol_changes import US_SYMBOL_CHANGES

#: The ``source`` of rows an admin adds.
OPERATOR_SOURCE = "operator"
#: The ``source`` shown for the curated seed (never stored in the lake).
BUNDLED_SOURCE = "bundled"
TARGET_KIND = "symbol_change"

_TICKER = r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,39}$"


class SymbolChangeView(BaseModel):
    old_symbol: str
    new_symbol: str
    #: First day under ``old_symbol``; ``None`` means from the start.
    valid_from: date | None = None
    #: The day the company stopped trading as ``old_symbol``.
    valid_to: date
    source: str
    note: str | None = None
    known_at: UtcDatetime | None = None
    #: Who added it (the audit row's actor); ``None`` for vendor and bundled rows.
    added_by: str | None = None
    #: Bundled rows live in code and cannot be removed here.
    removable: bool


class _Reason(BaseModel):
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _stripped(cls, value: str) -> str:
        text = value.strip()
        if len(text) < 3:
            raise ValueError("say why in a few words")
        return text


class SymbolChangeCreate(_Reason):
    old_symbol: str = Field(pattern=_TICKER)
    new_symbol: str = Field(pattern=_TICKER)
    valid_from: date | None = None
    valid_to: date

    @model_validator(mode="after")
    def _sane(self) -> Self:
        if self.old_symbol.upper() == self.new_symbol.upper():
            raise ValueError("the old and new symbols must differ")
        if self.valid_from is not None and self.valid_from > self.valid_to:
            raise ValueError("valid_from must be on or before valid_to")
        return self


class SymbolChangeDelete(_Reason):
    old_symbol: str = Field(pattern=_TICKER)
    valid_to: date
    source: str = Field(min_length=1, max_length=64)


def _key(old_symbol: str, valid_to: date, source: str) -> str:
    """The audit row's ``target_id``: the table's primary key."""
    return f"{old_symbol}|{valid_to.isoformat()}|{source}"


def _date(value: Any) -> date | None:
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


class SymbolChangeService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def list(self, principal: Principal) -> list[SymbolChangeView]:
        """Stored rows (vendor and operator), then the bundled seed; each
        group by ``valid_to``."""
        require(principal, Permission.OPERATIONS_RUN)
        with self._ctx.lake() as lake:
            frame = lake.get_symbol_changes()
        added_by = self._added_by()
        stored = []
        for row in frame.to_dict("records"):
            valid_to = _date(row["valid_to"])
            assert valid_to is not None  # NOT NULL in the table
            source = str(row["source"])
            known = row.get("known_at")
            stored.append(
                SymbolChangeView(
                    old_symbol=str(row["old_symbol"]),
                    new_symbol=str(row["new_symbol"]),
                    valid_from=_date(row.get("valid_from")),
                    valid_to=valid_to,
                    source=source,
                    note=None if row.get("note") is None or pd.isna(row["note"]) else row["note"],
                    known_at=None if known is None or pd.isna(known) else known,
                    added_by=added_by.get(_key(str(row["old_symbol"]), valid_to, source)),
                    removable=True,
                )
            )
        bundled = [
            SymbolChangeView(
                old_symbol=old,
                new_symbol=new,
                valid_to=day,
                source=BUNDLED_SOURCE,
                removable=False,
            )
            for old, new, day in sorted(US_SYMBOL_CHANGES, key=lambda r: (r[2], r[0]))
        ]
        return [*stored, *bundled]

    def add(
        self, principal: Principal, request: SymbolChangeCreate, *, ip: str | None = None
    ) -> SymbolChangeView:
        """Store one operator row (an existing key is replaced) and audit it."""
        require(principal, Permission.OPERATIONS_RUN)
        frame = pd.DataFrame(
            [
                {
                    "old_symbol": request.old_symbol,
                    "new_symbol": request.new_symbol,
                    "valid_from": request.valid_from,
                    "valid_to": request.valid_to,
                    "source": OPERATOR_SOURCE,
                    "note": request.reason,
                }
            ]
        )
        with self._ctx.lake() as lake:
            lake.upsert_symbol_changes(frame)
        key = _key(request.old_symbol, request.valid_to, OPERATOR_SOURCE)
        with self._ctx.state() as state:
            AuditLog(state).record(
                principal.actor,
                "symbol_change.added",
                TARGET_KIND,
                key,
                details={
                    "old_symbol": request.old_symbol,
                    "new_symbol": request.new_symbol,
                    "valid_from": request.valid_from,
                    "valid_to": request.valid_to,
                    "reason": request.reason,
                },
                ip=ip,
            )
        return next(v for v in self.list(principal) if _key_of(v) == key)

    def remove(
        self, principal: Principal, request: SymbolChangeDelete, *, ip: str | None = None
    ) -> SymbolChangeView:
        """Delete one stored row and audit it. Bundled rows are not stored,
        so asking for one is a 404 like any other missing row."""
        require(principal, Permission.OPERATIONS_RUN)
        key = _key(request.old_symbol, request.valid_to, request.source)
        found = [v for v in self.list(principal) if v.removable and _key_of(v) == key]
        if not found:
            raise NotFoundError(f"no stored symbol change {key!r}")
        with self._ctx.lake() as lake:
            if not lake.delete_symbol_change(request.old_symbol, request.valid_to, request.source):
                raise NotFoundError(f"no stored symbol change {key!r}")
        row = found[0]
        with self._ctx.state() as state:
            AuditLog(state).record(
                principal.actor,
                "symbol_change.removed",
                TARGET_KIND,
                key,
                details={
                    "old_symbol": row.old_symbol,
                    "new_symbol": row.new_symbol,
                    "valid_from": row.valid_from,
                    "valid_to": row.valid_to,
                    "source": row.source,
                    "reason": request.reason,
                },
                ip=ip,
            )
        return row

    def _added_by(self) -> dict[str, str]:
        """The latest ``symbol_change.added`` actor per key."""
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT target_id, actor FROM audit_log WHERE action = 'symbol_change.added'"
                " ORDER BY id"
            )
        return {r["target_id"]: r["actor"] for r in rows}


def _key_of(view: SymbolChangeView) -> str:
    return _key(view.old_symbol, view.valid_to, view.source)
