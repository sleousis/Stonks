"""The order controls of a paper book (REQ-PORT-PRE-9).

A paper soak should test the controls that will guard real money. So a book
on simulated fills runs the same three order rules as a book at a broker,
with the same settings: the notional caps (``live_notional_caps``), the
share cap (``live_share_caps``) and the price band (``price_band``).

:class:`PaperControls` rides on ``RiskContext.paper`` and carries what those
rules read: what was already sent today. There is no broker, so there are no
quotes, and the price band works from the latest close. The other live
safeguards (the allocation, the account rules, the protections) need a real
account, so they stay off.

``[production] paper_controls = false`` turns it off. Backtests and model
books never carry it.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date

from stonks.execution.brokers.base import Quote
from stonks.logging import get_logger
from stonks.production.live.context import owner_portfolios, sent_notional_today
from stonks.store.state import SqliteState

__all__ = ["PaperControls", "paper_controls"]

_log = get_logger("stonks.production.live.paper_controls")


@dataclass(frozen=True)
class PaperControls:
    portfolio_id: str
    sent_today: float = 0.0
    sent_today_user: float = 0.0
    sent_today_global: float = 0.0
    sent_problem: str | None = None
    quotes: Mapping[str, Quote] = field(default_factory=dict[str, Quote])
    market_orders_only: bool = False

    def room_left(self, cap: float | None, sent: float) -> float | None:
        """What is left of a daily ``cap`` after ``sent`` (``None``: no cap)."""
        return None if cap is None else max(cap - sent, 0.0)


def paper_controls(state: SqliteState, portfolio_id: str, as_of: date) -> PaperControls:
    """The controls of ``portfolio_id`` for a run on ``as_of``. Never raises:
    when today's orders cannot be read the day caps leave no room, as for a
    live book."""
    try:
        return PaperControls(
            portfolio_id=portfolio_id,
            sent_today=sent_notional_today(state, as_of, portfolio_ids=[portfolio_id]),
            sent_today_user=sent_notional_today(
                state, as_of, portfolio_ids=owner_portfolios(state, portfolio_id)
            ),
            sent_today_global=sent_notional_today(state, as_of),
        )
    except Exception as exc:
        _log.error("paper.controls_unreadable", portfolio_id=portfolio_id, error=str(exc))
        unknown = "today's orders could not be read"
        return PaperControls(portfolio_id, math.inf, math.inf, math.inf, unknown)
