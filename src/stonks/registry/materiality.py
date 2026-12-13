"""The materiality tier of a strategy (REQ-STRAT-INV-7, SR 26-2).

How much hangs on a strategy follows from who follows it, so nobody sets
the tier by hand:

- ``real_money``: a portfolio at a real-money stage follows it in approve
  or auto (:func:`stonks.production.live.stages.real_money_books`). A paused
  follow counts, so the tier never reads too low;
- ``paper``: someone follows it any other way, alerts only included;
- ``research``: nobody follows it.

The tier sets how often an approved strategy is reviewed
(``[registry] review_every_days*``, :mod:`stonks.registry.reviews`).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

from stonks.store.state import SqliteState

__all__ = ["MaterialityTier", "materiality_tiers"]

MaterialityTier = Literal["research", "paper", "real_money"]


def materiality_tiers(
    state: SqliteState, strategy_ids: Iterable[str]
) -> dict[str, MaterialityTier]:
    """The tier of each strategy in ``strategy_ids``."""
    # imported here: the registry sits below production
    from stonks.production.live.stages import real_money_books

    ids = sorted(set(strategy_ids))
    if not ids:
        return {}
    marks = ", ".join("?" for _ in ids)
    followed = {
        r["strategy_id"]
        for r in state.sql(
            "SELECT DISTINCT strategy_id FROM subscriptions"
            f" WHERE enabled = 1 AND strategy_id IN ({marks})",
            ids,
        )
    }
    out: dict[str, MaterialityTier] = {}
    for sid in ids:
        if sid not in followed:
            out[sid] = "research"
        else:
            out[sid] = "real_money" if real_money_books(state, sid) else "paper"
    return out
