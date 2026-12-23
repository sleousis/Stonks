"""What a change of the tax settings does to past sales (REQ-BOOKS-TAX-24).
Pure. Not tax advice.

Both sides are the same fills replayed under two settings. Sales are
compared per ticker and day, because UK share matching treats a day's sales
as one."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date

from stonks.tax.lots import Convert, Disposal

#: A difference under half a cent is rounding, not a change.
_CENT = 0.005


@dataclass
class SaleResult:
    """One ticker's sales of one day, in the base currency."""

    ticker: str
    day: date
    quantity: float = 0.0
    #: ``None`` when no FX rate converts a part of it, or a part has no known cost.
    gain: float | None = 0.0
    long_term_gain: float | None = 0.0
    wash_sale_disallowed: float | None = 0.0
    #: The lots closed, so a sale that closes other lots at the same gain
    #: still counts as changed.
    lots: dict[tuple[int, str], float] = field(default_factory=dict)


@dataclass(frozen=True)
class SaleChange:
    ticker: str
    day: date
    quantity: float
    before: SaleResult
    after: SaleResult


def sale_results(
    disposals: Iterable[Disposal], to_base: Convert
) -> dict[tuple[str, date], SaleResult]:
    out: dict[tuple[str, date], SaleResult] = {}
    for d in disposals:
        r = out.setdefault((d.ticker, d.disposed), SaleResult(d.ticker, d.disposed))
        r.quantity += d.quantity
        lot = (d.open_fill_id, d.matching)
        r.lots[lot] = r.lots.get(lot, 0.0) + d.quantity
        proceeds = to_base(d.proceeds, d.currency, d.sale_day)
        cost = d.cost_in_base(to_base)
        wash = to_base(d.wash_sale_disallowed, d.currency, d.disposed)
        if proceeds is None or cost is None or wash is None:
            r.gain = r.long_term_gain = r.wash_sale_disallowed = None
        elif r.gain is not None:
            gain = proceeds - cost + wash
            r.gain += gain
            r.wash_sale_disallowed = (r.wash_sale_disallowed or 0.0) + wash
            if d.holding_period == "long":
                r.long_term_gain = (r.long_term_gain or 0.0) + gain
    return out


def changed_sales(
    before: Mapping[tuple[str, date], SaleResult],
    after: Mapping[tuple[str, date], SaleResult],
    *,
    same_currency: bool = True,
) -> list[SaleChange]:
    """The sales whose lots or figures differ, newest first. In another base
    currency (``same_currency`` false) every sale differs."""
    out: list[SaleChange] = []
    for key in before.keys() | after.keys():
        blank = SaleResult(*key)
        old, new = before.get(key, blank), after.get(key, blank)
        if same_currency and _same(old, new):
            continue
        out.append(SaleChange(*key, max(old.quantity, new.quantity), old, new))
    return sorted(out, key=lambda c: (c.day, c.ticker), reverse=True)


def _same(a: SaleResult, b: SaleResult) -> bool:
    figures = (
        (a.gain, b.gain),
        (a.long_term_gain, b.long_term_gain),
        (a.wash_sale_disallowed, b.wash_sale_disallowed),
    )
    for x, y in figures:
        if (x is None) != (y is None):
            return False
        if x is not None and y is not None and abs(x - y) >= _CENT:
            return False
    return a.lots.keys() == b.lots.keys() and all(
        abs(q - b.lots[lot]) < 1e-9 for lot, q in a.lots.items()
    )
