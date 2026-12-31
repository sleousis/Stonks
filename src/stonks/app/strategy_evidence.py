"""The evidence level of registered strategies, read from the stores
(REQ-LEAD-LIB-2). The ladder itself is :mod:`stonks.production.evidence_level`.

Nothing here reads who follows a strategy, in which portfolio or with what
money, so the level is the same for everybody (REQ-LEAD-LIB-5).
"""

from __future__ import annotations

import importlib
from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from stonks.app.fair_tests import FairTests
from stonks.config import Settings
from stonks.core.protocols import needed
from stonks.lab.lockbox_answers import code_key, first_answer, rules_key
from stonks.logging import get_logger
from stonks.production.evidence_level import EvidenceLevel, evidence_level
from stonks.production.golive import PaperPeriod, load_paper_period
from stonks.production.pnl import PnlRow, load_pnl
from stonks.registry.store import StrategyHandle, StrategyRegistry
from stonks.store.state import SqliteState
from stonks.strategies.rules.meaning import rule_inside

__all__ = ["EvidenceReader", "built_strategy"]

_log = get_logger("stonks.app.strategy_evidence")

#: The shortest window of a test that says something of past years.
_PAST_YEARS = timedelta(days=365)


def built_strategy(class_path: str, params: dict[str, Any]) -> Any | None:
    """The strategy with its settings, ``None`` when its class cannot be
    loaded here (a person's code runs in the sandbox only)."""
    try:
        module_name, cls_name = class_path.split(":", 1)
        return getattr(importlib.import_module(module_name), cls_name)(dict(params))
    except Exception:
        return None


class EvidenceReader:
    """Over one open ``SqliteState``."""

    def __init__(self, state: SqliteState, registry: StrategyRegistry, settings: Settings) -> None:
        self._state = state
        self._registry = registry
        self._settings = settings

    def read(
        self,
        handle: StrategyHandle,
        strategy: Any | None,
        *,
        paper: tuple[PaperPeriod, Sequence[PnlRow]] | None = None,
    ) -> EvidenceLevel:
        """``strategy`` is :func:`built_strategy` of the handle. ``paper`` is
        its paper period and its whole test book, when the caller has them."""
        if paper is None:
            paper = (
                load_paper_period(self._state, self._registry, handle.id),
                load_pnl(self._state, strategy_id=handle.id),
            )
        period, book = paper
        key = (
            code_key(handle.class_path, handle.params) if strategy is None else rules_key(strategy)
        )
        # an answer on an older model says nothing of the one that trades now
        since = period.live_version[1] if period.live_version else None
        answer = first_answer(self._state, key, since=since)
        return evidence_level(
            period,
            book,
            self._settings.golive,
            tested=not needed(period.reports) and self._seen_tested(handle.id, strategy),
            lockbox=None if answer is None else answer.answer,
        )

    def _seen_tested(self, strategy_id: str, strategy: Any | None) -> bool:
        """Its maker saw a test of these very rules over at least a year in
        the Studio before putting it on trial."""
        rule = None if strategy is None else rule_inside(strategy)
        if rule is None:
            return False
        rows = self._state.sql(
            "SELECT id FROM strategy_drafts WHERE registered_strategy_id = ? AND kind = 'rule'"
            " AND lineage_id IS NOT NULL ORDER BY created_at, id LIMIT 1",
            [strategy_id],
        )
        if not rows:
            return False
        lineage = FairTests(self._settings, self._state).lineage_of(str(rows[0]["id"]))
        return bool(
            self._state.sql(
                "SELECT 1 FROM flow_looks k WHERE k.lineage_id = ? AND k.meaning = ?"
                " AND k.kind != 'signal_ic'"
                " AND julianday(k.window_end) - julianday(k.window_start) >= ?"
                " AND EXISTS (SELECT 1 FROM flow_look_runs r"
                "   WHERE r.look_id = k.id AND r.status = 'shown') LIMIT 1",
                [lineage, rule.meaning, _PAST_YEARS.days],
            )
        )
