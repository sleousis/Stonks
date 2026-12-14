"""Data exports: the rows and the files of the person's earlier exports go
with the account."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext


class ExportsHook(AccountDataHook):
    area = "exports"
    order = 40
    personal: ClassVar[tuple[tuple[str, str], ...]] = (("account_exports", "user_id"),)

    def erase(self, ctx: EraseContext) -> None:
        rows = ctx.state.sql("SELECT path FROM account_exports WHERE user_id = ?", [ctx.user_id])
        super().erase(ctx)
        if ctx.data_dir is not None:
            ctx.files += [ctx.data_dir / r["path"] for r in rows if r["path"]]
            ctx.files.append(ctx.data_dir / "exports" / ctx.user_id)
