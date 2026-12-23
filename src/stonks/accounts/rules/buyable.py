"""Which instruments an account may not buy, asked before any order is
decided (REQ-LEAD-START-3).

The account rules act on orders once they are decided. A rule that judges
the instrument alone (``instrument_only``: the restricted list, the key
information document rule) drops the same buy on every day, so it can be
asked about every instrument a strategy can choose. A strategy that loses
part of its list is not the strategy that was tested, so the gate into
broker paper fails while any such instrument is left (see
:func:`stonks.production.live.gates.buyable_check`).

This module is a helper of the rules package, not a rule: it registers
nothing.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from stonks.accounts.rules import (
    AccountBook,
    AccountRuleInputs,
    AccountRulesSettings,
    OrderView,
    registered_account_rules,
)
from stonks.core.types import Order


@dataclass(frozen=True)
class Unbuyable:
    ticker: str
    rule: str
    reason: str


def unbuyable(
    inputs: AccountRuleInputs,
    tickers: Iterable[str],
    settings: AccountRulesSettings | None = None,
) -> list[Unbuyable]:
    """Each ticker an opening buy of which an instrument-only rule drops,
    with the first rule that drops it and its reason, sorted by ticker."""
    settings = settings or AccountRulesSettings()
    rules = [r for r in registered_account_rules(inputs.profile) if r.instrument_only]
    book = AccountBook(
        settled_cash=None,
        available_funds=None,
        cash_by_currency={},
        positions={},
        base_currency=inputs.profile.base_currency,
    )
    out: list[Unbuyable] = []
    for ticker in sorted(set(tickers)):
        facts = inputs.instruments.get(ticker)
        currency = (facts.currency if facts and facts.currency else None) or (
            inputs.profile.base_currency
        )
        view = OrderView(
            order=Order(client_id=f"buyable:{ticker}", ticker=ticker, side="buy", quantity=1.0),
            opening=True,
            price=None,
            currency=currency.upper(),
        )
        for rule in rules:
            verdict = rule.check(view, 1.0, book, inputs, settings)
            if verdict is not None and verdict.action == "drop":
                out.append(Unbuyable(ticker=ticker, rule=rule.name, reason=verdict.reason))
                break
    return out


def strategy_choices(params: Mapping[str, Any], universe: Sequence[str]) -> list[str]:
    """The instruments a strategy can choose: the ``ticker`` or ``tickers``
    its parameters name, else every name of the trading universe it ranks."""
    one = params.get("ticker")
    if isinstance(one, str) and one.strip():
        return [one.strip()]
    many = params.get("tickers")
    if isinstance(many, list | tuple) and many:
        return [str(t).strip() for t in many if str(t).strip()]
    return list(universe)
