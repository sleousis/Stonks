"""Regular investing plans: the person's plans, their versions, their dates
and the lists they marked."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook


class PlansHook(AccountDataHook):
    area = "plans"
    personal: ClassVar[tuple[tuple[str, str], ...]] = (
        ("invest_plan_lines", "owner_id"),
        ("invest_plan_dates", "owner_id"),
        ("invest_plan_versions", "owner_id"),
        ("invest_plans", "owner_id"),
    )
