"""Statement imports: the uploaded statements and their lines go. The
orders and fills an import made stay with the portfolio."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext, ExportContext, Rows


class ImportsHook(AccountDataHook):
    area = "imports"
    personal: ClassVar[tuple[tuple[str, str], ...]] = (("statement_imports", "user_id"),)
    handles: ClassVar[tuple[str, ...]] = ("statement_import_holdings",)

    def erase(self, ctx: EraseContext) -> None:
        ctx.delete(
            "statement_import_holdings",
            "import_id IN (SELECT id FROM statement_imports WHERE user_id = ?)",
            [ctx.user_id],
        )
        super().erase(ctx)

    def export(self, ctx: ExportContext) -> dict[str, Rows]:
        out = super().export(ctx)
        out["statement_import_holdings"] = ctx.rows(
            "statement_import_holdings",
            "import_id IN (SELECT id FROM statement_imports WHERE user_id = ?)",
            [ctx.user_id],
        )
        return out
