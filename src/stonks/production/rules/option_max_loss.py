"""Max loss per option structure (roadmap 17.4; design section 5).

Every opening option unit must have a defined max loss:

- ``max_loss_per_group``: its max loss at most this share of equity;
- ``max_loss_total``: what every option position in the book can lose once
  this unit is in it, at most this share of equity. It is read from the
  positions (``stonks.options.risk.book_max_loss``), so it counts the
  units kept earlier in the same pass and needs no position groups. Shares
  the unit buys itself count at their price.

Max loss is measured from the unit's cost at the marks
(``stonks.options.risk.max_loss``). Short calls may be covered by shares
the book holds and has not pledged to other short calls: the loss counted
is then what the unit adds to holding those shares (a covered call adds
none). A unit with unbounded loss is always dropped while the rule is on.
Off by default.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from stonks.options.risk import (
    OptionRiskView,
    book_max_loss,
    current_value,
    max_loss,
    uncovered_shorts,
)
from stonks.production.rules import Breach, RiskContext, register_rule
from stonks.production.rules._options import (
    OptionRiskRule,
    Unit,
    apply_unit,
    equity,
    unit_positions,
)


class OptionMaxLossSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_loss_per_group: float | None = Field(default=None, ge=0.0)
    max_loss_total: float | None = Field(default=None, ge=0.0)

    @property
    def active(self) -> bool:
        return self.max_loss_per_group is not None or self.max_loss_total is not None


def free_cover(book: Mapping[str, float], view: OptionRiskView, underlying: str) -> float:
    """Shares of ``underlying`` held and not pledged to short calls. A long
    call frees shares only when it expires on or after the short one."""
    legs = [
        (c, qty)
        for instrument, qty in book.items()
        if (c := view.contract(instrument)) is not None and c.underlying == underlying
    ]
    pledged = sum(units for _, units in uncovered_shorts(legs, "call"))
    return max(book.get(underlying, 0.0) - pledged, 0.0)


def incremental_max_loss(
    positions: Mapping[str, float],
    book: Mapping[str, float],
    view: OptionRiskView,
    *,
    cost: float | None = None,
) -> float:
    """Max loss of ``positions`` given the book's free shares as cover, from
    ``cost`` (what they cost to open; default: their value at the marks)."""
    base = max_loss(positions, view, cost=cost)
    if not math.isinf(base):
        return base
    legs = [(c, q) for k, q in positions.items() if (c := view.contract(k)) is not None]
    cover: dict[str, float] = {}
    for underlying in {c.underlying for c, _ in legs}:
        own = [(c, q) for c, q in legs if c.underlying == underlying]
        shorts = uncovered_shorts(own, "call", positions.get(underlying, 0.0))
        if shorts:
            need = sum(units for _, units in shorts)
            cover[underlying] = min(need, free_cover(book, view, underlying))
    if not cover:
        return math.inf
    covered = dict(positions)
    for underlying, qty in cover.items():
        covered[underlying] = covered.get(underlying, 0.0) + qty
    shares_value = current_value(cover, view)
    if shares_value is None:
        return math.inf
    with_cover = max_loss(covered, view, cost=None if cost is None else cost + shares_value)
    return max(with_cover - shares_value, 0.0)


@register_rule
class OptionMaxLoss(OptionRiskRule):
    name = "option_max_loss"
    order = 9

    def check_unit(
        self,
        unit: Unit,
        book: Mapping[str, float],
        ctx: RiskContext,
        view: OptionRiskView,
        settings: Any,
    ) -> Breach | None:
        s: OptionMaxLossSettings = settings
        value = equity(ctx)
        loss = incremental_max_loss(unit_positions(unit), book, view)
        if math.isinf(loss):
            return Breach("unbounded or unknown max loss")
        if s.max_loss_per_group is not None and loss > s.max_loss_per_group * value:
            return Breach(
                f"max loss {loss:.2f} over {s.max_loss_per_group:.2%} of equity {value:.2f}",
                limit=s.max_loss_per_group * value,
                observed=loss,
            )
        if s.max_loss_total is not None:
            after = dict(book)
            apply_unit(after, unit)
            bought = {
                k: q for k, q in unit_positions(unit).items() if q > 0 and view.contract(k) is None
            }
            shares_at_risk = current_value(bought, view)
            total = book_max_loss(after, view)
            if math.isinf(total) or shares_at_risk is None:
                return Breach("the book's max loss is unbounded or unknown")
            total += shares_at_risk
            if total > s.max_loss_total * value:
                return Breach(
                    f"book max loss {total:.2f} over {s.max_loss_total:.2%} of equity {value:.2f}",
                    limit=s.max_loss_total * value,
                    observed=total,
                )
        return None
