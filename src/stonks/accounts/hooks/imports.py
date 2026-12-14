"""Statement imports: the import records, their lines and the saved column
mappings go. The
orders and fills an import made stay with the portfolio."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext, ExportContext, Rows

#: Tables whose rows belong to an import (``import_id``).
_LINES = ("statement_import_holdings", "statement_import_duplicates")


class ImportsHook(AccountDataHook):
    area = "imports"
    personal: ClassVar[tuple[tuple[str, str], ...]] = (
        ("statement_imports", "user_id"),
        ("statement_mappings", "user_id"),
    )
    handles: ClassVar[tuple[str, ...]] = _LINES

    def erase(self, ctx: EraseContext) -> None:
        for table in _LINES:
            ctx.delete(
                table,
                "import_id IN (SELECT id FROM statement_imports WHERE user_id = ?)",
                [ctx.user_id],
            )
        super().erase(ctx)

    def export(self, ctx: ExportContext) -> dict[str, Rows]:
        out = super().export(ctx)
        for table in _LINES:
            out[table] = ctx.rows(
                table,
                "import_id IN (SELECT id FROM statement_imports WHERE user_id = ?)",
                [ctx.user_id],
            )
        return out
