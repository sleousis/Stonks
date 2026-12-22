"""How many settings the lab ever tried for a registered strategy (P2).

A Sharpe or a return means little without it, so the tear sheet and the
leaderboard show it beside the figures (REQ-LAB-LEDG-8).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from stonks.lab.trials import TrialLedger


def strategy_trials(state: Any, strategy_id: str, class_path: str) -> int:
    """Trials of the strategy's Studio draft, when it came from one (every
    rule draft shares one class), else of its class over every lab run."""
    ledger = TrialLedger(state, Path())  # the counts read no file
    rows = state.sql(
        "SELECT id FROM strategy_drafts WHERE registered_strategy_id = ?", [strategy_id]
    )
    if rows:
        return ledger.n_trials_draft(str(rows[0]["id"]))
    return ledger.n_trials(class_path)
