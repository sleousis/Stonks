"""Operational records about the person, kept under the pseudonymous id:
the jobs they started and the halts that named them. They explain what
the system did and hold no free text the person wrote."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook


class RecordsHook(AccountDataHook):
    area = "records"
    order = 85
    kept: ClassVar[tuple[tuple[str, str], ...]] = (
        ("jobs", "owner_id"),
        ("risk_halts", "user_id"),
    )
