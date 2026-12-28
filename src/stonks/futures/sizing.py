"""Futures sized by full contract value (REQ-LEAD-FUT-3).

A weight is a share of the book's value held as full contract value
(price times multiplier times contracts), never as margin. Three steps:

1. Each target becomes whole contracts, rounded toward zero.
2. The total contract value stays at or below ``max_gross`` times the
   book's value (1.0 by default: no leverage).
3. A ``gap`` move (20% by default) against every position at once must
   leave the book's cash above the initial margin the exchange asks for.

Steps 2 and 3 take one contract at a time off the largest position until
they hold. A contract with no known margin is not opened: the gap check
cannot be shown safe without it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from stonks.core.futures import FuturesContract
from stonks.futures.settings import FuturesSettings

__all__ = ["FuturesTarget", "GapCheck", "SizedBook", "gap_check", "size_book"]


@dataclass(frozen=True)
class FuturesTarget:
    contract: FuturesContract
    price: float
    #: Signed share of the book's value as full contract value.
    weight: float


@dataclass(frozen=True)
class GapCheck:
    gross: float
    gap_loss: float
    margin: float
    cash_after_gap: float

    @property
    def ok(self) -> bool:
        return self.cash_after_gap > self.margin


@dataclass(frozen=True)
class SizedBook:
    contracts: dict[str, int]
    check: GapCheck
    notes: list[str] = field(default_factory=list)


def _value(contract: FuturesContract, price: float) -> float:
    return abs(price) * contract.notional_per_point


def gap_check(
    positions: Mapping[str, int],
    prices: Mapping[str, float],
    contracts: Mapping[str, FuturesContract],
    equity: float,
    gap: float,
) -> GapCheck:
    """The book after a ``gap`` move against every position."""
    gross = sum(abs(q) * _value(contracts[s], prices[s]) for s, q in positions.items() if q)
    margin = sum(abs(q) * float(contracts[s].initial_margin or 0.0) for s, q in positions.items())
    loss = gap * gross
    return GapCheck(gross=gross, gap_loss=loss, margin=margin, cash_after_gap=equity - loss)


def size_book(
    targets: Sequence[FuturesTarget], equity: float, settings: FuturesSettings | None = None
) -> SizedBook:
    """Whole contracts for ``targets`` on a book worth ``equity``."""
    cfg = settings or FuturesSettings()
    notes: list[str] = []
    book: dict[str, int] = {}
    contracts: dict[str, FuturesContract] = {}
    prices: dict[str, float] = {}
    for t in targets:
        c = t.contract
        contracts[c.symbol] = c
        prices[c.symbol] = t.price
        if not c.priceable:
            notes.append(f"{c.symbol}: no price, missing {', '.join(c.missing())}")
            book[c.symbol] = 0
            continue
        if not (t.price > 0) or equity <= 0:
            book[c.symbol] = 0
            continue
        if t.weight and c.initial_margin is None:
            notes.append(f"{c.symbol}: not opened, the exchange margin is not known")
            book[c.symbol] = 0
            continue
        raw = t.weight * equity / _value(c, t.price)
        book[c.symbol] = int(raw)  # toward zero

    def largest() -> str | None:
        held = [s for s, q in book.items() if q]
        if not held:
            return None
        return max(held, key=lambda s: (abs(book[s]) * _value(contracts[s], prices[s]), s))

    def take_one(reason: str) -> bool:
        s = largest()
        if s is None:
            return False
        book[s] -= 1 if book[s] > 0 else -1
        if reason not in notes:
            notes.append(reason)
        return True

    check = gap_check(book, prices, contracts, equity, cfg.gap)
    while check.gross > cfg.max_gross * equity + 1e-9:
        if not take_one(f"cut to keep contract value at or below {cfg.max_gross:.0%} of the book"):
            break
        check = gap_check(book, prices, contracts, equity, cfg.gap)
    while check.gross > 0 and not check.ok:
        if not take_one(f"cut so a {cfg.gap:.0%} gap leaves cash above the exchange margin"):
            break
        check = gap_check(book, prices, contracts, equity, cfg.gap)
    return SizedBook(contracts=dict(book), check=check, notes=notes)
