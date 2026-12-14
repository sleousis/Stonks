"""Universes: who owns a stored universe lives in the state file, the
definition (name, description, spec) in the lake.

Erase keeps both (REQ-DATA-GOV-6, REQ-UNIV-OPEN-6). Lab runs, screens and
the daily tick may name a universe, and its definition is a list of tickers
or a rule, not personal data. Ownership passes to an admin: the one who
deleted the account, else the longest-serving active admin. The sharing
switch stays as it was, and the audit row lists the universes. Export holds the ownership rows and, when the
caller has the lake, the definitions themselves.
"""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext, ExportContext, Rows
from stonks.logging import get_logger

_log = get_logger("stonks.accounts.hooks.universes")

_COLS = ("id", "kind", "name", "description", "spec_json", "created_at", "updated_at")
LAKE_TABLE = "universe_definitions"


class UniversesHook(AccountDataHook):
    area = "universes"
    order = 80
    kept: ClassVar[tuple[tuple[str, str], ...]] = (("universe_access", "owner_id"),)

    def erase(self, ctx: EraseContext) -> None:
        """Hand the person's universes to an admin. With no admin left (a
        replayed deletion) they stay under the pseudonymous id, still
        private: never ownerless, which would open them to everyone."""
        super().erase(ctx)
        ids: list[str] = []
        if ctx.has("universe_access"):
            rows = ctx.state.sql(
                "SELECT universe_id FROM universe_access WHERE owner_id = ? ORDER BY universe_id",
                [ctx.user_id],
            )
            ids = [r["universe_id"] for r in rows]
        heir = self._heir(ctx) if ids else None
        if heir is not None:
            ctx.state.execute(
                "UPDATE universe_access SET owner_id = ?, updated_at = ? WHERE owner_id = ?",
                [heir, ctx.now, ctx.user_id],
            )
        ctx.details.update(universes=ids, universes_to=heir)

    @staticmethod
    def _heir(ctx: EraseContext) -> str | None:
        """The admin who takes over: the deleting admin, else the
        longest-serving active one who is not leaving too."""
        admins = ctx.state.sql(
            "SELECT id FROM users WHERE role = 'admin' AND status = 'active'"
            " AND kind = 'human' AND deleted_at IS NULL AND deletion_due_at IS NULL"
            " AND id <> ? ORDER BY created_at, id",
            [ctx.user_id],
        )
        ids = [r["id"] for r in admins]
        by = ctx.actor.removeprefix("user:")
        return by if by in ids else next(iter(ids), None)

    def export(self, ctx: ExportContext) -> dict[str, Rows]:
        out = super().export(ctx)
        ids = [r["universe_id"] for r in out.get("universe_access", [])]
        if ids and ctx.lake is not None:
            out[LAKE_TABLE] = self._definitions(ctx, ids)
        return out

    @staticmethod
    def _definitions(ctx: ExportContext, ids: list[str]) -> Rows:
        assert ctx.lake is not None
        marks = ", ".join("?" for _ in ids)
        try:
            with ctx.lake() as lake:
                rows = lake.con.execute(
                    f"SELECT {', '.join(_COLS)} FROM {LAKE_TABLE} WHERE id IN ({marks})"
                    " ORDER BY id",
                    ids,
                ).fetchall()
        except Exception as exc:  # the lake is busy or missing: say so in the file
            _log.warning("account.export.lake_unreadable", error_type=type(exc).__name__)
            return [{"note": "the universe definitions could not be read; export again later"}]
        return [dict(zip(_COLS, row, strict=True)) for row in rows]
