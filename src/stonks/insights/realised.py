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

Both are summed per trade currency and rounded to the cent, and again in
the portfolio's base currency at each closing day's rate. The period report
(:mod:`stonks.app.period_report`) prints a realised figure in the base
currency too, so it is the third one compared.

The journal pairs lots by sleeve first (each strategy closes what it
opened) while tax pairs them FIFO per ticker, so two sleeves holding one
ticker at different prices can realise the same total in a different
period. The nightly check reports that as a difference, which is what it
is for: someone looks.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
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
    @property
    def currency(self) -> str | None: ...


class _Disposal(Protocol):
    @property
    def disposed(self) -> date: ...
    @property
    def proceeds(self) -> float: ...
    @property
    def cost_basis(self) -> float: ...
    @property
    def cost_known(self) -> bool: ...
    @property
    def currency(self) -> str | None: ...


@dataclass(frozen=True)
class Realised:
    """One gain or loss: the day it closed, its trade currency, the amount."""

    day: date
    currency: str
    amount: float


def per_currency(rows: Iterable[Realised]) -> dict[str, float]:
    """The sum per trade currency, to the cent."""
    sums: dict[str, float] = {}
    for r in rows:
        sums[r.currency] = sums.get(r.currency, 0.0) + r.amount
    return _round(sums)


def in_base(
    rows: Iterable[Realised],
    base: str,
    convert: Callable[[float, str, str, date], float | None],
) -> float | None:
    """The sum in ``base``, each row at its own day's rate. ``None`` when a
    rate is missing: a partial sum is no figure to compare."""
    total = 0.0
    for r in rows:
        value = convert(r.amount, r.currency, base, r.day)
        if value is None:
            return None
        total += value
    return total


def _round(sums: Mapping[str, float]) -> dict[str, float]:
    return {k: round(v, 2) for k, v in sums.items()}


def journal_realised(
    trades: Iterable[_Leg],
    start: date,
    end: date,
    currency_of: Mapping[str, str] | None = None,
    default_currency: str = "USD",
) -> list[Realised]:
    """Closed legs exiting in ``[start, end]``: P&L less dividends, in the
    currency the trade's source named, else ``currency_of`` its ticker, else
    ``default_currency``."""
    out: list[Realised] = []
    for t in trades:
        exit_at = t.exit_at
        if t.is_open or exit_at is None:
            continue
        day = exit_at.date() if hasattr(exit_at, "date") else exit_at  # type: ignore[union-attr]
        if not start <= day <= end:  # type: ignore[operator]
            continue
        ccy = t.currency or (currency_of or {}).get(t.ticker) or default_currency
        out.append(Realised(day, ccy.upper(), t.pnl - t.dividends))  # type: ignore[arg-type]
    return out


def tax_realised(
    disposals: Iterable[_Disposal],
    start: date,
    end: date,
    default_currency: str = "USD",
) -> list[Realised]:
    """Disposals closed in ``[start, end]``: proceeds less cost, before wash
    sales, in the trade currency. A disposal of unknown cost has no gain."""
    return [
        Realised(d.disposed, (d.currency or default_currency).upper(), d.proceeds - d.cost_basis)
        for d in disposals
        if d.cost_known and start <= d.disposed <= end
    ]


@dataclass(frozen=True)
class RealisedAgreement:
    journal: dict[str, float]
    tax: dict[str, float]
    #: journal less tax, per currency, only where they differ by a cent or more.
    differences: dict[str, float] = field(default_factory=dict)
    #: ``journal``, ``tax`` and ``report`` in the base currency. Empty when a
    #: rate is missing.
    base: dict[str, float] = field(default_factory=dict)
    #: journal less ``tax`` and less ``report``, where a cent or more apart.
    base_differences: dict[str, float] = field(default_factory=dict)

    @property
    def agrees(self) -> bool:
        return not self.differences and not self.base_differences


def compare_realised(
    journal: Mapping[str, float],
    tax: Mapping[str, float],
    base: Mapping[str, float | None] | None = None,
) -> RealisedAgreement:
    """Journal less tax per currency (a missing one counts as zero), and the
    journal less every other figure of ``base``. A figure that could not be
    converted is left out."""
    diffs: dict[str, float] = {}
    for ccy in sorted({*journal, *tax}):
        diff = round(journal.get(ccy, 0.0) - tax.get(ccy, 0.0), 2)
        if abs(diff) >= CENT:
            diffs[ccy] = diff
    known = {k: v for k, v in (base or {}).items() if v is not None}
    apart = {
        k: round(known["journal"] - v, 2)
        for k, v in known.items()
        if "journal" in known and abs(known["journal"] - v) >= CENT
    }
    return RealisedAgreement(
        journal=dict(journal),
        tax=dict(tax),
        differences=diffs,
        base=_round(known),
        base_differences=apart,
    )
