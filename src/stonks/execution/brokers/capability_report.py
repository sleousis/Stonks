"""What a portfolio needs from its broker, and what the broker lacks
(REQ-EXEC-BRK-18).

Each live capability is an optional protocol (``base.CAPABILITIES``). A
portfolio needs some of them, by its account profile:

| Capability | Needed by | Without it |
|---|---|---|
| ``account`` | every book: the account rules | opening orders are refused (SAFE-6) |
| ``what_if`` | a margin account: ``margin_what_if`` | opening orders are refused (SAFE-9) |
| ``quotes`` | every book: the pre-open price check | opening tickets are held at the open |
| ``stops`` | every book: protective stops | real money needs the owner's written word |
| ``borrow`` | a book that may short: the locate rule | short sales are refused |
| ``executions`` | every book: reconciliation | fills are booked from order states |

Each rule that needs a capability already fails closed for opens when the
broker lacks it. ``stops`` fails closed one step earlier: the gate to real
money does not pass without them (REQ-EXEC-DOWN-10). This module only says
so, so the portfolio page can show "not available at this broker" next to
each one instead of a rule being skipped in silence.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from stonks.execution.brokers.base import broker_capabilities

CapabilityName = Literal["account", "what_if", "quotes", "stops", "borrow", "executions"]

#: The status of a capability the broker lacks.
NOT_AVAILABLE = "not available at this broker"
AVAILABLE = "available"


@dataclass(frozen=True)
class CapabilityNeed:
    """One capability a portfolio needs, why, and what happens without it."""

    name: CapabilityName
    label: str
    needed_for: str
    when_missing: str


_NEEDS: dict[CapabilityName, CapabilityNeed] = {
    "account": CapabilityNeed(
        "account",
        "Account balances",
        "The account rules check cash and buying power before each order.",
        "Opening orders are refused. Closes still go out.",
    ),
    "what_if": CapabilityNeed(
        "what_if",
        "What-if margin preview",
        "A margin account asks the broker what each opening order does to its margin.",
        "Opening orders are refused. Closes still go out.",
    ),
    "quotes": CapabilityNeed(
        "quotes",
        "Real-time quotes",
        "Opening tickets are checked against the latest price before the open.",
        "Opening tickets are held at the open. Closes still go out.",
    ),
    "stops": CapabilityNeed(
        "stops",
        "Protective stops",
        "A stop order waits at the broker and sells when the price falls too far, even while"
        " Stonks is off.",
        "No position has a stop at this broker. Real money needs you to accept that in writing.",
    ),
    "borrow": CapabilityNeed(
        "borrow",
        "Borrow and locate",
        "A short sale needs shares to borrow.",
        "Short sales are refused.",
    ),
    "executions": CapabilityNeed(
        "executions",
        "Executions",
        "Reconciliation books one fill per broker execution, with its commission.",
        "Fills are booked from order states, so commissions may be missing.",
    ),
}


def needed_capabilities(*, margin: bool, allow_short: bool) -> tuple[CapabilityNeed, ...]:
    """What a book with this account profile needs, in display order."""
    names: list[CapabilityName] = ["account"]
    if margin:
        names.append("what_if")
    names.extend(("quotes", "stops"))
    if allow_short:
        names.append("borrow")
    names.append("executions")
    return tuple(_NEEDS[n] for n in names)


@dataclass(frozen=True)
class CapabilityStatus:
    """One needed capability and whether the broker has it."""

    name: CapabilityName
    label: str
    needed_for: str
    when_missing: str
    available: bool

    @property
    def status(self) -> str:
        return AVAILABLE if self.available else NOT_AVAILABLE


def capability_report(broker: object, needs: Iterable[CapabilityNeed]) -> list[CapabilityStatus]:
    """Each need of ``needs`` with whether ``broker`` offers it."""
    have = broker_capabilities(broker)
    return [
        CapabilityStatus(
            name=n.name,
            label=n.label,
            needed_for=n.needed_for,
            when_missing=n.when_missing,
            available=n.name in have,
        )
        for n in needs
    ]
