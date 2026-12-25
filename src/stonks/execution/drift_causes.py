"""What a drift item is worth and what most likely caused it
(REQ-EXEC-REC-13).

A drift item says what Stonks expects and what the broker holds. This
module adds the rest a person needs to settle it without reading logs: the
difference in money and a suggested cause. It is pure: the check in
``production/live/checks.py`` gathers the :class:`DriftEvidence`.

A cause is a suggestion, never an explanation. It does not make an item
``explained`` and it never closes a halt.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from stonks.execution.drift import DriftCause, DriftItem

__all__ = ["DriftEvidence", "OpenQuantity", "suggest_cause", "with_causes"]

_EPS = 1e-6

#: Kinds whose cause follows from the kind alone.
_BY_KIND: Mapping[str, DriftCause] = {
    "unknown_position": "external_trade",
    "missing_order": "pending_fill",
    "order_state": "pending_fill",
    "unknown_execution": "pending_fill",
    "unresolved_order": "pending_fill",
    "statement_missing_execution": "pending_fill",
    "statement_extra_execution": "late_report",
    "statement_commission": "late_report",
    "commission_missing": "late_report",
    "cash": "cash_movement",
    "settled_cash": "cash_movement",
    "rules_mismatch": "external_trade",
}


@dataclass(frozen=True)
class OpenQuantity:
    """What an order of ours may still trade. Signed, a sale is negative."""

    ticker: str
    remaining: float


@dataclass(frozen=True)
class DriftEvidence:
    """What the check knows beyond the two sides it compared."""

    #: Orders that may have filled at the broker before Stonks booked it.
    open_orders: Sequence[OpenQuantity] = ()
    #: The ratios of the latest splits per ticker (new shares per old).
    splits: Mapping[str, Sequence[float]] = field(default_factory=dict[str, Sequence[float]])
    #: The last known price per ticker, in the instrument's own currency.
    prices: Mapping[str, float] = field(default_factory=dict[str, float])


def with_causes(items: Iterable[DriftItem], evidence: DriftEvidence) -> list[DriftItem]:
    return [
        replace(i, cause=suggest_cause(i, evidence), value=_value(i, evidence.prices))
        for i in items
    ]


def suggest_cause(item: DriftItem, evidence: DriftEvidence) -> DriftCause | None:
    """The likeliest cause, or ``None`` when nothing points to one."""
    if item.kind == "position_qty":
        return _position_cause(item, evidence)
    if item.kind == "unknown_order":
        # a reference that looks like ours is no hand-placed order
        return "external_trade" if item.hand_placed else None
    return _BY_KIND.get(item.kind)


def _position_cause(item: DriftItem, evidence: DriftEvidence) -> DriftCause:
    gap = item.difference or 0.0
    for order in evidence.open_orders:
        same_way = order.remaining * gap > 0
        if order.ticker == item.key and same_way and abs(gap) <= abs(order.remaining) + _EPS:
            return "pending_fill"
    ours, theirs = item.ours, item.broker
    if isinstance(ours, int | float) and isinstance(theirs, int | float) and ours * theirs > 0:
        ratio = theirs / ours
        known = evidence.splits.get(item.key, ())
        if any(_same(ratio, r) or _same(ratio, 1 / r) for r in known) or _looks_like_split(ratio):
            return "corporate_action"
    return "external_trade"


def _looks_like_split(ratio: float) -> bool:
    """A whole number of new shares per old one, or a reverse split of five
    or more into one. A half or a third is more often a sale by hand."""
    if ratio > 1:
        return ratio >= 2 - _EPS and _same(ratio, round(ratio))
    return 1 / ratio >= 5 - _EPS and _same(1 / ratio, round(1 / ratio))


def _same(a: float, b: float) -> bool:
    return abs(a - b) <= _EPS * max(1.0, abs(b))


def _value(item: DriftItem, prices: Mapping[str, float]) -> float | None:
    """The size of the difference in money. The cash kinds are money already."""
    gap = item.difference
    if gap is None:
        return None
    if item.kind in ("cash", "settled_cash", "statement_commission"):
        return abs(gap)
    if item.kind == "rules_mismatch":
        return abs(gap) if item.key == "settled_cash" else None
    price = prices.get(item.ticker or "")
    return abs(gap) * price if price is not None else None
