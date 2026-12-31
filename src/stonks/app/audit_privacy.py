"""What an admin may read of another person's acts in the audit log
(REQ-API-AUTH-18, REQ-QUAL-OPEN-24).

An admin sees who did what, when and on which portfolio. They never see
what another person traded, wrote or moved: admins see totals only, and
the audit log is no way around that. So the details of a private act are
replaced unless the reader did it or owns the portfolio. The table itself
keeps every detail.
"""

from __future__ import annotations

import json

#: Acts whose details hold positions, orders, tickets, plans, the journal,
#: cash flows, tax records, imports or broker account data. An entry is a
#: prefix of the action name.
PRIVATE_ACTIONS: tuple[str, ...] = (
    "cash_flow.",
    "connection.link",
    "connection.sync",
    # Its target is the ticker a person holds.
    "holding.",
    # The strategy and tickers a person trades during the day.
    "intraday.set",
    "journal.",
    "live.allocation_set",
    "order.",
    # A regular investing plan: its amount, its mix and what was bought.
    "plan.",
    "planner.",
    # The path ids of a plain write: an order's id can name its ticker.
    "request.write",
    "retirement_choice.",
    "statement.",
    "tax_lot_picks.",
    "tax_settings.",
    "tax_year.",
    "ticket.",
)

HIDDEN_DETAILS = json.dumps({"hidden": "Only the owner reads the details of this."})


def is_hidden(action: str, *, actor: str, owner_id: str | None, reader_id: str) -> bool:
    """Whether ``reader_id`` may not read this row's details. ``owner_id``
    is the owner of the row's portfolio, or None without one: then only the
    person who acted reads them."""
    if not action.startswith(PRIVATE_ACTIONS):
        return False
    return reader_id != owner_id and actor != f"user:{reader_id}"


def visible_target(target_kind: str, target_id: str | None) -> str | None:
    """The object's id on a hidden row. An order's id can name its ticker
    and side (``2026-03-20:pf_x:s1:AAPL.US:buy``) and a holding's id is its
    ticker, so both are left out."""
    return None if target_kind in ("order", "holding") else target_id
