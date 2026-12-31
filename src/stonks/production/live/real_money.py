"""Which portfolios trade real money, in one place.

A portfolio trades real money when its live stage is ``live_small`` or
``live_scale``, or when it is the default portfolio and the system broker
(``[brokers]``) is a live account. The halts (resume and clear), Run now on
live jobs and the quarterly controls review all read this one answer, so a
step-up or a typed phrase never depends on which page asked.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from stonks.production.live.stages import get_stage, stages_enabled, trades_real_money
from stonks.store.state import SqliteState


def _default_is_live(settings: Any) -> bool:
    """``settings`` are the app's, or the tick's own (``TickSettings``),
    which carry the answer already."""
    from stonks.execution.brokers import broker_mode

    resolved = getattr(settings, "broker_mode", None)
    if resolved is not None:
        return resolved == "live"
    try:
        return broker_mode(settings) == "live"
    except Exception:  # a broken broker block reads as live: the safe side
        return True


def portfolio_trades_real_money(state: SqliteState, settings: Any, portfolio_id: str) -> bool:
    """Whether orders of ``portfolio_id`` are real money."""
    from stonks.accounts.models import DEFAULT_PORTFOLIO_ID

    if trades_real_money(get_stage(state, portfolio_id)):
        return True
    return portfolio_id == DEFAULT_PORTFOLIO_ID and _default_is_live(settings)


def run_trades_real_money(settings: Any, books: int | None) -> bool | None:
    """Whether a trading run now sends real-money orders: the system broker is
    a live account, or ``books`` (:func:`stages.real_money_books`) trade
    through their own broker. ``None`` when ``books`` could not be read and
    the system broker does not settle it: unknown, never "no"."""
    if _default_is_live(settings):
        return True
    return None if books is None else books > 0


def any_real_money(state: SqliteState, settings: Any, portfolio_ids: Iterable[str]) -> bool:
    return any(portfolio_trades_real_money(state, settings, p) for p in portfolio_ids)


def real_money_portfolios(state: SqliteState, settings: Any) -> list[str]:
    """The ids of the active portfolios that trade real money, sorted."""
    from stonks.accounts.models import DEFAULT_PORTFOLIO_ID

    found: set[str] = set()
    if stages_enabled(state):
        rows = state.sql(
            "SELECT id FROM portfolios WHERE status = 'active'"
            " AND live_stage IN ('live_small', 'live_scale')"
        )
        found |= {str(r["id"]) for r in rows}
    if _default_is_live(settings):
        rows = state.sql(
            "SELECT id FROM portfolios WHERE id = ? AND status = 'active'", [DEFAULT_PORTFOLIO_ID]
        )
        found |= {str(r["id"]) for r in rows}
    return sorted(found)
