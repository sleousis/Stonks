"""A book's ledger in the shares of one day.

The ledger keeps a fill, and an order that finished, in the shares of its
own day. A broker's account, a price and a working stop count in today's.
Over a 4 for 1 split the two differ by four, so whoever compares them has to
carry the older one over the split first: 100 shares with a stop at 180
become 400 shares with a stop at 45.

:class:`ShareBasis` is the one rule for that. It takes the splits from the
lake, and those the book's own daily run already recorded in
``corporate_action_ledger``: they still count while the lake cannot be read.

A daily run that handles a split rewrites the orders still working then, and
the fills those orders had, in new shares (``production.corporate_actions``).
Such a row must not be carried over that split a second time. A fill says how
far it was moved (:meth:`ShareBasis.fill_factor`). An order does not, so
:meth:`ShareBasis.order_factor` reads it from when the split was handled.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime

from stonks.core.corporate_actions import CorporateActions, Split
from stonks.core.types import Order
from stonks.execution.reconcile import NON_TERMINAL_STATUSES
from stonks.production.corporate_actions import LEDGER, ledger_enabled
from stonks.store.corporate_actions import new_events
from stonks.store.state import SqliteState


@dataclass(frozen=True)
class ShareBasis:
    """Carries quantities and prices of one book into the shares of day
    ``on``. A factor is the number of those shares one older share became:
    quantities multiply by it and prices divide by it."""

    on: date
    actions: CorporateActions
    #: When the daily run handled each split of the book: (ticker, ex-date).
    handled: Mapping[tuple[str, date], datetime] = field(
        default_factory=dict[tuple[str, date], datetime]
    )

    def factor(self, ticker: str, day: date) -> float:
        """For a price or a quantity in the shares of ``day``."""
        return self.actions.split_factor(ticker, after=day, through=self.on)

    def fill_factor(self, ticker: str, day: date, *, moved: float) -> float:
        """For a fill row booked on ``day``. ``moved``: its
        ``fills.split_factor``, the splits it was already carried over. When
        none of them can be read, the row is the only one who knows, and it
        stays as it is."""
        if moved != 1.0 and not self.actions.splits(ticker, after=day, through=date.max):
            return 1.0
        return self.factor(ticker, day) / moved

    def order_factor(self, ticker: str, day: date, *, status: str, updated_at: str) -> float:
        """For an order row decided on ``day`` with this ``status`` and
        ``updated_at``: one that was still working when the daily run handled
        a split was rewritten then."""
        factor = 1.0
        for split in self.actions.splits(ticker, after=day, through=self.on):
            if not self._rewrote(split, status, updated_at):
                factor *= split.ratio
        return factor

    def _rewrote(self, split: Split, status: str, updated_at: str) -> bool:
        """Whether the daily run already put a row of that order in the new
        shares of ``split``."""
        handled = self.handled.get((split.ticker, split.ex_date))
        if handled is None:
            return False
        return status in NON_TERMINAL_STATUSES or _moment(updated_at) > handled


def share_basis(
    state: SqliteState, portfolio_id: str, actions: CorporateActions | None, *, on: date
) -> ShareBasis:
    """The basis of ``portfolio_id`` on day ``on``. ``actions``: the lake's
    events for its tickers, ``None`` when the lake could not be read."""
    known = actions if actions is not None else CorporateActions()
    if not ledger_enabled(state):
        return ShareBasis(on, known)
    rows = state.sql(
        f"SELECT ticker, ex_date, value, applied_at FROM {LEDGER}"
        " WHERE portfolio_id = ? AND kind = 'split'",
        [portfolio_id],
    )
    booked: dict[str, dict[date, float]] = {}
    handled: dict[tuple[str, date], datetime] = {}
    for r in rows:
        day = date.fromisoformat(r["ex_date"])
        booked.setdefault(r["ticker"], {})[day] = float(r["value"])
        handled[(r["ticker"], day)] = _moment(r["applied_at"])
    unlisted: list[Split] = []
    twice: list[Split] = []
    for ticker, by_day in booked.items():
        listed = known.splits(ticker, after=date.min, through=date.max)
        days = {s.ex_date for s in listed}
        unlisted += [Split(ticker, d, ratio) for d, ratio in by_day.items() if d not in days]
        # one the book handled under the date another vendor gave it counts once
        new = new_events(listed, by_day, day=lambda s: s.ex_date, value=lambda s: s.ratio)
        twice += [s for s in listed if s.ex_date not in by_day and s not in new]
    kept = [e for events in known.without(twice).by_ticker.values() for e in events]
    return ShareBasis(on, CorporateActions.from_events([*kept, *unlisted]), handled)


def order_in_new_shares(order: Order, factor: float) -> Order:
    """``order`` in the shares ``factor`` of which one of its own became:
    more shares, each at a lower price, for the same money."""
    if factor == 1.0:
        return order
    limit, stop = order.limit_price, order.stop_price
    return replace(
        order,
        quantity=order.quantity * factor,
        limit_price=None if limit is None else limit / factor,
        stop_price=None if stop is None else stop / factor,
    )


def _moment(raw: object) -> datetime:
    at = datetime.fromisoformat(str(raw))
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)
