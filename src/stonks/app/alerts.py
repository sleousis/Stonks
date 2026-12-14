"""AlertService — the persisted notification feed (written by
:class:`stonks.notify.StoreNotifier`), newest first."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from stonks.app.context import AppContext
from stonks.app.pagination import Page
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, allowed, require
from stonks.auth.principal import Principal
from stonks.notify import NotificationLevel
from stonks.notify.bridge import OPS_KEY_PREFIX
from stonks.notify.events import Category


class AlertView(BaseModel):
    id: int
    level: NotificationLevel
    title: str
    message: str
    #: The notification's structured fields (tick id, as_of, ...), redacted.
    context: dict[str, Any]
    created_at: UtcDatetime


class AlertService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def list(
        self,
        principal: Principal,
        *,
        level: NotificationLevel | None = None,
        categories: list[Category] | None = None,
        limit: int,
        offset: int,
    ) -> Page[AlertView]:
        require(principal, Permission.READ)
        operator = principal.scope.is_service or allowed(principal, Permission.OPERATIONS_RUN)
        if principal.scope.is_service:
            clause, params = " WHERE 1 = 1", []
        elif operator:
            clause, params = " WHERE (user_id = ? OR user_id IS NULL)", [principal.user_id]
        else:
            clause, params = " WHERE user_id = ?", [principal.user_id]
        if operator and "store" in self._ctx.settings.notify.backends:
            # The store wrote the global row; the admins' outbox copies of the
            # same ops alert stay in their own feeds, not twice here.
            clause += " AND NOT (user_id IS NOT NULL AND COALESCE(dedupe_key, '') LIKE ?)"
            params.append(f"{OPS_KEY_PREFIX}%")
        if level:
            clause += " AND level = ?"
            params.append(level)
        if categories:
            # The operator store writes no category: those count as system.
            marks = ", ".join("?" for _ in categories)
            nulls = " OR category IS NULL" if "system" in categories else ""
            clause += f" AND (category IN ({marks}){nulls})"
            params.extend(categories)
        with self._ctx.state() as state:
            total = int(state.sql(f"SELECT COUNT(*) FROM alerts{clause}", params)[0][0])
            rows = state.sql(
                f"SELECT * FROM alerts{clause} ORDER BY id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            )
        items = [
            AlertView(
                id=r["id"],
                level=r["level"],
                title=r["title"],
                message=r["message"],
                context=json.loads(r["context_json"] or "{}"),
                created_at=datetime.fromisoformat(r["created_at"]),
            )
            for r in rows
        ]
        return Page[AlertView](items=items, total=total, limit=limit, offset=offset)
