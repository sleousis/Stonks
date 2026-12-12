"""What has to happen before a connection can be removed (REQ-EXEC-CONN-11).

Removing a connection unlinks and archives every portfolio that trades
through it. That is refused while one of them still has business at the
broker, so nothing is left working with no way to see or cancel it (P28):

- working orders (sent and not finished): cancel them first.
- waiting tickets (awaiting approval or approved, not sent): approve or
  reject them first.
- a live stage above ``sim_paper``: demote the portfolio to ``sim_paper``
  first.

:func:`unlink_blockers` returns one plain sentence per portfolio that
blocks, naming the portfolio and the steps. Empty: the connection may go.
"""

from __future__ import annotations

from collections.abc import Sequence

from stonks.store.state import SqliteState

#: Ledger states of an order still working at the broker. ``pending``
#: (being sent) and ``unknown`` (a send that timed out) count too: the
#: broker may hold them.
WORKING_ORDER_STATES: tuple[str, ...] = (
    "pending",
    "submitted",
    "accepted",
    "partially_filled",
    "pending_cancel",
    "unknown",
)


def _plural(n: int, word: str) -> tuple[str, str]:
    """``("1 order", "it")`` or ``("2 orders", "them")``."""
    return (f"{n} {word}", "it") if n == 1 else (f"{n} {word}s", "them")


def unlink_blockers(state: SqliteState, portfolio_ids: Sequence[str]) -> list[str]:
    """One sentence per portfolio in ``portfolio_ids`` that may not be
    unlinked yet, with what to do first. Empty when none blocks."""
    from stonks.production.live.stages import DEFAULT_STAGE, get_stage, stages_enabled
    from stonks.production.tickets import OPEN_STATUSES

    staged = stages_enabled(state)
    out: list[str] = []
    for pid in portfolio_ids:
        rows = state.sql("SELECT name FROM portfolios WHERE id = ?", [pid])
        name = rows[0]["name"] if rows else pid
        steps: list[str] = []
        marks = ", ".join("?" for _ in WORKING_ORDER_STATES)
        working = state.sql(
            "SELECT COUNT(*) FROM orders WHERE portfolio_id = ?"
            f" AND COALESCE(state, status) IN ({marks})",
            [pid, *WORKING_ORDER_STATES],
        )[0][0]
        if working:
            what, it = _plural(working, "working order")
            steps.append(f"{what} (cancel {it} first)")
        open_marks = ", ".join("?" for _ in OPEN_STATUSES)
        waiting = state.sql(
            f"SELECT COUNT(*) FROM order_tickets WHERE portfolio_id = ? AND status IN ({open_marks})",
            [pid, *sorted(OPEN_STATUSES)],
        )[0][0]
        if waiting:
            what, it = _plural(waiting, "waiting ticket")
            steps.append(f"{what} (approve or reject {it} first)")
        stage = get_stage(state, pid) if staged else DEFAULT_STAGE
        if stage != DEFAULT_STAGE:
            steps.append(f"live stage {stage} (demote it to {DEFAULT_STAGE} first)")
        if steps:
            out.append(f"portfolio {name!r} has " + ", ".join(steps))
    return out
