"""Sign-in tries: rows keyed by the email typed at the sign-in page, not by
a user id. Erase deletes the ones with the person's address, while the
``users`` row still holds it.

They are never exported: anyone can type any address there, so a row says
nothing about the person (``accounts/data_export.py``).
"""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext


class SignInsHook(AccountDataHook):
    area = "sign_ins"
    handles: ClassVar[tuple[str, ...]] = ("login_attempts", "login_refusals")

    def erase(self, ctx: EraseContext) -> None:
        for table in self.handles:
            ctx.delete(table, "email = (SELECT email FROM users WHERE id = ?)", [ctx.user_id])
