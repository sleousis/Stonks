"""The most an order of an options strategy can lose, known before entry
(REQ-LEAD-OPT-3).

Every order that opens a position for a strategy passes :func:`known_loss`,
on paper and with real money. It answers with the worst loss in the
contracts' currency and in euro, and what covers it, or with the reason
the order is refused:

- only the structures the strategy registered, never a bare short option:
  a position whose loss has no limit is refused at every approval level;
- the loss counts from the order's own net limit, before the broker's
  fees, so a better fill can only lose less;
- **cash** covers a loss when the account's cash, less what its other
  option positions already need, is at least the loss. **Shares** cover a
  short call when enough of them are free;
- the orders of one day are taken in turn: cash and shares that cover one
  of them no longer cover the next;
- with no exchange rate to euro (or to the account's currency) the loss
  cannot be shown or covered, so the order is refused.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from stonks.core.combos import ComboOrder
from stonks.core.types import Portfolio
from stonks.options.live.approval import ApprovalLevel
from stonks.options.risk import OptionRiskView, group_positions, max_loss, reg_t_requirement
from stonks.options.strategy import OptionStrategy
from stonks.production.rules.option_max_loss import incremental_max_loss

#: ``(amount, from, to)`` in another currency, or ``None`` with no rate.
Convert = Callable[[float, str, str], float | None]

#: The structure of a plain share purchase (a covered strategy's shares).
SHARES = "shares"


@dataclass(frozen=True)
class KnownLoss:
    amount: float
    currency: str
    eur: float
    covered_by: Literal["cash", "shares"]

    def preview(self) -> dict[str, object]:
        """What the ticket shows."""
        return {
            "max_loss": round(self.amount, 2),
            "max_loss_currency": self.currency,
            "max_loss_eur": round(self.eur, 2),
            "covered_by": self.covered_by,
        }


def strategy_level(level: ApprovalLevel) -> ApprovalLevel:
    """The approval level a strategy works under. ``naked`` is for a
    person's own orders: a strategy gets ``spreads`` at most."""
    return "spreads" if level == "naked" else level


def _cost(combo: ComboOrder) -> float | None:
    """What the order pays at its net limit (negative: it receives)."""
    if combo.net_limit is None:
        return None
    contract = next((leg.contract for leg in combo.legs if leg.contract is not None), None)
    return combo.net_limit * combo.quantity * (contract.multiplier if contract else 1.0)


def known_loss(
    combo: ComboOrder,
    strategy: OptionStrategy,
    *,
    account: Portfolio,
    view: OptionRiskView,
    base_currency: str,
    convert: Convert,
) -> KnownLoss | str:
    """The order's worst loss, or why it may not open."""
    if combo.structure not in (*strategy.structures, SHARES):
        return f"{combo.structure} is not one of the structures {strategy.id} may open"
    cost = _cost(combo)
    if cost is None:
        return "the order has no limit, so its worst loss is not known"
    positions = combo.signed_quantities()
    currency = next((leg.contract.currency for leg in combo.option_legs if leg.contract), "USD")
    if not combo.option_legs:
        if any(q <= 0 for q in positions.values()):
            return "a strategy may not sell shares short"
        loss: float = cost
        covered: Literal["cash", "shares"] = "cash"
    else:
        loss, covered = max_loss(positions, view, cost=cost), "cash"
        if math.isinf(loss):
            loss = incremental_max_loss(positions, account.positions, view, cost=cost)
            covered = "shares"
    if math.isinf(loss):
        return "its loss has no limit (a short option nothing covers)"
    eur = convert(loss, currency, "EUR")
    if eur is None:
        return f"no exchange rate from {currency} to EUR, so its worst loss cannot be shown"
    if covered == "cash":
        why = _cash_gap(loss, currency, account, view, base_currency, convert)
        if why is not None:
            return why
    return KnownLoss(loss, currency, eur, covered)


def known_losses(
    combos: Sequence[ComboOrder],
    strategy: OptionStrategy,
    *,
    account: Portfolio,
    view: OptionRiskView,
    base_currency: str,
    convert: Convert,
) -> tuple[dict[str, KnownLoss], dict[str, str]]:
    """The worst loss of each order that may open, by order id, and why each
    of the others may not."""
    losses: dict[str, KnownLoss] = {}
    refused: dict[str, str] = {}
    for combo in combos:
        found = known_loss(
            combo,
            strategy,
            account=account,
            view=view,
            base_currency=base_currency,
            convert=convert,
        )
        if isinstance(found, str):
            refused[combo.client_id] = found
            continue
        losses[combo.client_id] = found
        account, view = _once_filled(combo, found, account, view, base_currency, convert)
    return losses, refused


def _once_filled(
    combo: ComboOrder,
    loss: KnownLoss,
    account: Portfolio,
    view: OptionRiskView,
    base_currency: str,
    convert: Convert,
) -> tuple[Portfolio, OptionRiskView]:
    """The account and its groups as if ``combo`` had filled at its limit."""
    legs = combo.signed_quantities()
    positions = dict(account.positions)
    for instrument, quantity in legs.items():
        positions[instrument] = positions.get(instrument, 0.0) + quantity
    paid = convert(_cost(combo) or 0.0, loss.currency, base_currency) or 0.0
    return (
        Portfolio(cash=account.cash - paid, positions=positions),
        replace(view, groups=(*view.groups, legs)),
    )


def _cash_gap(
    loss: float,
    currency: str,
    account: Portfolio,
    view: OptionRiskView,
    base_currency: str,
    convert: Convert,
) -> str | None:
    """Why the account's cash does not cover ``loss``, or ``None``."""
    reserved = _reserved(account.positions, view)
    if math.isinf(reserved):
        return "the account holds a short option with no limit on its loss"
    need = convert(loss, currency, base_currency)
    kept = convert(reserved, currency, base_currency)
    if need is None or kept is None:
        return f"no exchange rate from {currency} to {base_currency}, so the cash cannot be checked"
    free = account.cash - kept
    if need > free + 1e-6:
        return (
            f"it can lose {need:.2f} {base_currency} and only"
            f" {max(free, 0.0):.2f} {base_currency} of cash is free to cover it"
        )
    return None


def _reserved(positions: Mapping[str, float], view: OptionRiskView) -> float:
    """What the options the account holds already need. Shares it holds cover
    its short calls first, so a covered call needs no cash."""
    options = {k: q for k, q in positions.items() if view.contract(k) is not None}
    free = {k: q for k, q in positions.items() if k not in options and q > 0}
    total = 0.0
    for group in group_positions(options, view.groups):
        short: dict[str, float] = {}
        for instrument, quantity in group.items():
            contract = view.contract(instrument)
            if contract is not None and contract.is_call:
                need = short.get(contract.underlying, 0.0) - quantity * contract.multiplier
                short[contract.underlying] = need
        for underlying, need in short.items():
            cover = min(max(need, 0.0), free.get(underlying, 0.0))
            if cover > 0:
                group[underlying] = cover
                free[underlying] -= cover
        total += reg_t_requirement(group, view)
    return total
