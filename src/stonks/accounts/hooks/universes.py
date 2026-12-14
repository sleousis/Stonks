"""Universes: who owns a stored universe lives in the state file, the
definition (name, description, spec) in the lake.

Erase keeps both. A universe can back registered strategies in the shared
catalog, and its definition is a list of tickers or a rule, not personal
data; the ownership row stays under the pseudonymous id, so a private
universe stays private. Export holds the ownership rows and, when the
caller has the lake, the definitions themselves.
"""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, ExportContext, Rows
from stonks.logging import get_logger

_log = get_logger("stonks.accounts.hooks.universes")

_COLS = ("id", "kind", "name", "description", "spec_json", "created_at", "updated_at")
LAKE_TABLE = "universe_definitions"


class UniversesHook(AccountDataHook):
    area = "universes"
    order = 80
    kept: ClassVar[tuple[tuple[str, str], ...]] = (("universe_access", "owner_id"),)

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
