"""The journal: playbooks, and what the person wrote on their own
portfolios (trade notes, labels, day plans and reviews, review images,
cash-flow notes). The trades themselves stay (REQ-BOOKS-SEC-4)."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext


class JournalHook(AccountDataHook):
    area = "journal"
    personal: ClassVar[tuple[tuple[str, str], ...]] = (
        ("journal_playbooks", "owner_id"),
        # Notes on a ticker or a playbook, such as saved assistant answers (CHAT-MSG-10).
        ("journal_subject_notes", "owner_id"),
    )
    portfolio_text: ClassVar[tuple[str, ...]] = (
        "trade_labels",
        "trade_annotations",
        "trade_review_versions",
        "journal_note_versions",
        "journal_notes",
        "journal_day_notes",
        "journal_review_images",
    )

    def erase(self, ctx: EraseContext) -> None:
        super().erase(ctx)
        for row in ctx.portfolios():
            ctx.update("portfolio_cash_flows", "note = NULL", "portfolio_id = ?", [row["id"]])
