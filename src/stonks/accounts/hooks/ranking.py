"""Saved ranking systems (REQ-LEAD-RANK-1)."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook


class RankingHook(AccountDataHook):
    area = "ranking"
    personal: ClassVar[tuple[tuple[str, str], ...]] = (("ranking_systems", "owner_id"),)
