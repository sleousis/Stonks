"""Realised P&L of a period, read two ways, and whether they agree
(REQ-BOOKS-PNL-16, P44 one source of truth).

- **Journal:** the closed round-trip legs (:func:`stonks.journal.trips.build_trades`)
  whose exit falls in the period. A leg's P&L carries the dividends paid
  while it was held. Those are income, not a realised gain, so they are
  taken out here.
- **Tax:** the disposals of the lot replay
  (:func:`stonks.tax.lots.realized_disposals`) closed in the period,
  proceeds less cost, before any wash sale adjustment. Run the replay with
  wash sales off: a disallowed loss also moves the basis of a later lot.

Both are summed per trade currency and rounded to the cent. The P&L report
(``/api/pnl``) carries no realised figure, so the two sums are the only ones
to compare. Converting both at the same day's rate keeps them equal in the
base currency.

The journal pairs lots by sleeve first (each strategy closes what it
opened) while tax pairs them FIFO per ticker, so two sleeves holding one
ticker at different prices can realise the same total in a different
period. The nightly check reports that as a difference, which is what it
is for: someone looks.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

#: Two figures agree when they are equal to the cent.
CENT = 0.005


class _Leg(Protocol):
    @property
    def is_open(self) -> bool: ...
    @property
    def exit_at(self) -> object: ...
    @property
    def pnl(self) -> float: ...
    @property
    def dividends(self) -> float: ...
    @property
    def ticker(self) -> str: ...


class _Disposal(Protocol):
    @property
    def disposed(self) -> date: ...
    @property
    def proceeds(self) -> float: ...
    @property
    def cost_basis(self) -> float: ...
    @property
    def currency(self) -> str | None: ...


def _round(sums: Mapping[str, float]) -> dict[str, float]:
    return {k: round(v, 2) for k, v in sums.items()}


def journal_realised(
    trades: Iterable[_Leg],
    start: date,
    end: date,
    currency_of: Mapping[str, str] | None = None,
    default_currency: str = "USD",
) -> dict[str, float]:
    """Closed legs exiting in ``[start, end]``: P&L less dividends, per
    trade currency (``currency_of`` by ticker, else ``default_currency``)."""
    sums: dict[str, float] = {}
    for t in trades:
        exit_at = t.exit_at
        if t.is_open or exit_at is None:
            continue
        day = exit_at.date() if hasattr(exit_at, "date") else exit_at  # type: ignore[union-attr]
        if not start <= day <= end:  # type: ignore[operator]
            continue
        ccy = (currency_of or {}).get(t.ticker) or default_currency
        sums[ccy] = sums.get(ccy, 0.0) + t.pnl - t.dividends
    return _round(sums)


def tax_realised(
    disposals: Iterable[_Disposal],
    start: date,
    end: date,
    default_currency: str = "USD",
) -> dict[str, float]:
    """Disposals closed in ``[start, end]``: proceeds less cost, before wash
    sales, per trade currency."""
    sums: dict[str, float] = {}
    for d in disposals:
        if not start <= d.disposed <= end:
            continue
        ccy = d.currency or default_currency
        sums[ccy] = sums.get(ccy, 0.0) + d.proceeds - d.cost_basis
    return _round(sums)


@dataclass(frozen=True)
class RealisedAgreement:
    journal: dict[str, float]
    tax: dict[str, float]
    #: journal less tax, per currency, only where they differ by a cent or more.
    differences: dict[str, float] = field(default_factory=dict)

    @property
    def agrees(self) -> bool:
        return not self.differences


def compare_realised(journal: Mapping[str, float], tax: Mapping[str, float]) -> RealisedAgreement:
    """Journal less tax per currency. A missing currency counts as zero."""
    diffs: dict[str, float] = {}
    for ccy in sorted({*journal, *tax}):
        diff = round(journal.get(ccy, 0.0) - tax.get(ccy, 0.0), 2)
        if abs(diff) >= CENT:
            diffs[ccy] = diff
    return RealisedAgreement(journal=dict(journal), tax=dict(tax), differences=diffs)
