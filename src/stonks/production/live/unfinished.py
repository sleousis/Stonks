"""Which orders of a book should have finished by now.

One rule, read by the start and end of day checks (``live/checks.py``) and
by the daily gate metrics (``live/gates.py``):

- an order is for one session, by its own market's calendar and the last
  time it was sent. One sent after the close is for the next session;
- a good-till-cancelled order, such as a protective stop, is for no
  session: it rests at the broker until it is hit or cancelled;
- an order whose market no calendar knows counts as left over, because
  nobody can say it is fine.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, time
from typing import Any

from stonks.core.options import is_option_id, parse_contract_id
from stonks.execution.drift import WORKING, LedgerOrder
from stonks.execution.order_state import state_from_status
from stonks.production.ledger import ledger_columns
from stonks.production.trading_moments import session_over
from stonks.scheduling.calendar import UnknownCalendarError, calendar_for_ticker
from stonks.store.state import SqliteState

#: What an order of a ticker, order type and execution algo that names no
#: time in force goes out with.
DefaultTif = Callable[[str, str, str | None], str]

#: States in which a good-till-cancelled order is at the broker as meant.
_RESTING = frozenset({"submitted", "accepted", "partially_filled"})


def row_state(row: Any) -> Any:
    """The fine state of an ``orders`` row."""
    return row["state"] or state_from_status(str(row["status"]))


def open_rows(state: SqliteState, portfolio_id: str) -> list[Any]:
    """The portfolio's orders that have not ended, oldest first. ``sent_at``
    is the last time each was sent: a rerun may send one again under the
    same client id, and ``created_at`` keeps the first time."""
    sent = "created_at"
    if "sent_at" in ledger_columns(state, "orders"):  # not on an older state DB
        sent = "COALESCE(sent_at, created_at)"
    return state.sql(
        "SELECT client_id, ticker, side, order_type, time_in_force, exec_algo, status, state,"
        f" {sent} AS sent_at FROM orders WHERE portfolio_id = ?"
        " AND status IN ('pending', 'partially_filled') ORDER BY created_at, client_id",
        [portfolio_id],
    )


def working_rows(state: SqliteState, portfolio_id: str) -> list[Any]:
    """The orders of :func:`open_rows` the broker works."""
    return [r for r in open_rows(state, portfolio_id) if row_state(r) in WORKING]


def _utc(when: datetime) -> datetime:
    return when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)


def _sent_at(row: Any) -> datetime:
    return _utc(datetime.fromisoformat(str(row["sent_at"])))


def order_session_over(row: Any, now: datetime, default_tif: DefaultTif) -> bool:
    """Whether the session the order ``row`` was sent for has ended, by its
    own market's calendar. A good-till-cancelled order is for no session.
    Raises ``UnknownCalendarError`` or ``ValueError`` when nobody can tell."""
    ticker = str(row["ticker"])
    tif = row["time_in_force"] or default_tif(ticker, str(row["order_type"]), row["exec_algo"])
    if tif == "gtc":
        return False
    market = parse_contract_id(ticker).underlying if is_option_id(ticker) else ticker
    return session_over(
        calendar_for_ticker(market), _sent_at(row), now, opening_auction=tif == "opg"
    )


def _left_over(row: Any, now: datetime, default_tif: DefaultTif) -> bool:
    try:
        return order_session_over(row, now, default_tif)
    except (UnknownCalendarError, ValueError):
        return True


def stuck_orders(
    state: SqliteState, portfolio_id: str, now: datetime, default_tif: DefaultTif
) -> list[LedgerOrder]:
    """Orders the broker still works although the session they were for is
    over at ``now``."""
    return [
        LedgerOrder(r["client_id"], r["ticker"], row_state(r))
        for r in working_rows(state, portfolio_id)
        if _left_over(r, now, default_tif)
    ]


def unfinished_orders(
    state: SqliteState, portfolio_id: str, day: date, now: datetime, default_tif: DefaultTif
) -> list[LedgerOrder]:
    """What keeps the session ``day`` from being clean: the orders sent by
    then that were left over when it ended (:func:`stuck_orders`), whenever
    they were sent, and those no broker answer covers. An order of unknown
    outcome counts whatever its session, and so does a good-till-cancelled
    order that is not resting at the broker: never sent, or with a cancel
    nobody confirmed."""
    moment = min(_utc(now), datetime.combine(day, time.max, tzinfo=UTC))
    out: list[LedgerOrder] = []
    for r in open_rows(state, portfolio_id):
        if _sent_at(r) > moment:
            continue
        fine = row_state(r)
        lost = fine == "unknown" or (r["time_in_force"] == "gtc" and fine not in _RESTING)
        if lost or _left_over(r, moment, default_tif):
            out.append(LedgerOrder(r["client_id"], r["ticker"], fine))
    return out
