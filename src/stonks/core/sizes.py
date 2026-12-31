"""The sizing seam: a strategy that picks its own sizes is asked once per
portfolio (REQ-FLOW-BLOCK-8, docs/design/visual-studio.md section 8).

The question is one portfolio's holdings, prices and date (:class:`SizeAsk`).
The answer names what to do with each stock: :class:`Enter` at a weight,
:class:`Keep` or :class:`Exit`. A held stock with no answer is kept.

:func:`orders_of` turns the answers into orders. The trading run, the backtest
and the intraday engine all call it, so they trade the same. It checks the
answers first (REQ-FLOW-TEST-4) and raises :class:`SizesRefused` for a weight
that is not a number, that takes the portfolio over 100% of its money, or
that is short in a portfolio or for a strategy that may not short. Nothing is
traded on a refused answer. What it returns still goes through the limits,
the risk rules, the lots and the halts like every other order: an answer has
no field that could reach them.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any

from stonks.core.types import Order, Portfolio

#: Rounding a sum of weights may carry past 1.
_ROUNDING = 1e-9
#: Names the other leg in the decision context of a pair's order.
PAIR_WITH = "pair_with"


class SizesRefused(ValueError):
    """Sizes no portfolio may trade. It keeps its holdings and trades nothing."""

    def __init__(self, ticker: str, problem: str) -> None:
        super().__init__(f"The strategy's own sizes were refused: {ticker} {problem}.")
        self.ticker = ticker
        self.problem = problem


@dataclass(frozen=True)
class SizeAsk:
    """One portfolio on one decision."""

    #: ``(score, ticker)`` of every stock that says buy, the best first.
    picks: Sequence[tuple[float, str]]
    portfolio: Portfolio
    prices: Mapping[str, float]
    as_of: Any
    #: The portfolio allows short positions.
    may_short: bool = False


@dataclass(frozen=True)
class Enter:
    """Open a position worth ``weight`` of the portfolio, below 0 for a short."""

    weight: float
    #: The other leg of a pair: a short is not opened without it.
    partner: str | None = None


@dataclass(frozen=True)
class Keep:
    """Hold what is held, whatever it grew to."""


@dataclass(frozen=True)
class Exit:
    """Close the whole position."""

    #: Its own stop or target closed it, which needs no score.
    price_stop: bool = False


SizeAnswer = Enter | Keep | Exit


@dataclass(frozen=True)
class BookTerms:
    """What the portfolio being decided lets a strategy size itself."""

    #: It is the only strategy the portfolio follows (REQ-FLOW-BLOCK-9).
    alone: bool = True
    may_short: bool = False


#: A strategy asked outside a portfolio (a model book, a check) is alone in
#: its book and may not short.
_ALONE = BookTerms()
_TERMS: ContextVar[BookTerms] = ContextVar("stonks_book_terms", default=_ALONE)


def book_terms() -> BookTerms:
    """The terms of the portfolio being decided, for a strategy that sizes
    itself. They reach it inside a wrapper too."""
    return _TERMS.get()


def equity_of(portfolio: Portfolio, prices: Mapping[str, float]) -> float:
    """Cash and holdings at ``prices``. A holding with no price counts as 0."""
    return portfolio.cash + sum(q * _price(prices, t) for t, q in portfolio.positions.items())


def decide_for_book(
    strategy: Any,
    picks: Sequence[tuple[float, str]],
    portfolio: Portfolio,
    prices: Mapping[str, float],
    as_of: Any,
    *,
    alone: bool,
    may_short: bool = False,
) -> list[Order]:
    """The orders ``strategy`` wants in one portfolio. Every caller that lets
    a strategy decide asks it here, so the terms are never forgotten."""
    shorts = may_short and bool(getattr(strategy, "supports_short", False))
    token = _TERMS.set(BookTerms(alone=alone, may_short=shorts))
    try:
        return strategy.decide(picks, portfolio, prices, as_of)
    finally:
        _TERMS.reset(token)


def orders_of(answers: Mapping[str, SizeAnswer], ask: SizeAsk, *, strategy_id: str) -> list[Order]:
    """``answers`` as orders, exits first. Raises :class:`SizesRefused`."""
    held = {t: float(q) for t, q in ask.portfolio.positions.items() if q}
    _check(answers, ask, held)
    stamp = ask.as_of.isoformat() if hasattr(ask.as_of, "isoformat") else str(ask.as_of)

    def order(side: Any, ticker: str, quantity: float) -> Order:
        return Order(
            client_id=f"{strategy_id}:{side}:{ticker}:{stamp}",
            ticker=ticker,
            side=side,
            quantity=quantity,
            strategy_id=strategy_id,
        )

    out: list[Order] = []
    for ticker, quantity in held.items():
        answer = answers.get(ticker)
        if isinstance(answer, Exit):
            close = order("sell" if quantity > 0 else "buy", ticker, abs(quantity))
            if quantity < 0:
                close = replace(close, position_effect="close")
            stopped = {"price_exit": True} if answer.price_stop else None
            out.append(replace(close, decision_context=stopped))
    equity = equity_of(ask.portfolio, ask.prices)
    cash = float(ask.portfolio.cash)
    for ticker, answer in answers.items():
        price = _price(ask.prices, ticker)
        if not isinstance(answer, Enter) or price <= 0 or equity <= 0:
            continue
        money = answer.weight * equity
        if money > 0:
            money = min(money, cash)  # only what is on hand, never a sale to come
            if money <= 0:
                continue
            cash -= money
        opened = order("buy" if money > 0 else "sell", ticker, abs(money) / price)
        if money < 0:
            opened = replace(opened, position_effect="open")
        if answer.partner is not None:
            opened = replace(opened, decision_context={PAIR_WITH: answer.partner})
        out.append(opened)
    return out


def _check(answers: Mapping[str, SizeAnswer], ask: SizeAsk, held: Mapping[str, float]) -> None:
    entering = 0.0
    for ticker, answer in answers.items():
        if not isinstance(answer, Enter):
            continue
        weight: Any = answer.weight  # a strategy may say anything
        if isinstance(weight, bool) or not isinstance(weight, int | float):
            raise SizesRefused(ticker, "has a size that is not a number")
        if not math.isfinite(weight) or weight == 0:
            raise SizesRefused(ticker, "has a size that is not a number above or below 0")
        if ticker in held:
            raise SizesRefused(ticker, "is held already and cannot be entered again")
        if weight < 0 and not ask.may_short:
            raise SizesRefused(ticker, "is a short position, and shorts are not allowed here")
        entering += abs(weight)
    if not entering:
        return
    equity = equity_of(ask.portfolio, ask.prices)
    kept = 0.0
    if equity > 0:
        kept = (
            sum(
                abs(q) * _price(ask.prices, t)
                for t, q in held.items()
                if not isinstance(answers.get(t), Exit)
            )
            / equity
        )
    if entering + kept > 1.0 + _ROUNDING:
        worst = max(
            (t for t, a in answers.items() if isinstance(a, Enter)),
            key=lambda t: abs(answers[t].weight),  # type: ignore[union-attr]
        )
        raise SizesRefused(worst, "takes the portfolio over 100% of its money")


def drop_lone_shorts(
    orders: Sequence[Order],
    positions: Mapping[str, float],
    opens: Callable[[Order], bool],
) -> list[Order]:
    """``orders`` without a short leg whose bought leg was dropped or cut to
    nothing on the way. A short alone is not the pair, and this only ever
    takes an order away."""
    bought = {o.ticker for o in orders if o.side == "buy" and opens(o)}
    bought |= {t for t, q in positions.items() if q > 0}
    return [
        o
        for o in orders
        if not (
            o.side == "sell"
            and opens(o)
            and (mate := (o.decision_context or {}).get(PAIR_WITH)) is not None
            and mate not in bought
        )
    ]


def _price(prices: Mapping[str, float], ticker: str) -> float:
    price = float(prices.get(ticker) or 0.0)
    return price if math.isfinite(price) else 0.0
