"""Hold what could not be scored.

A strategy sells a name it holds once it has no opinion on it any more. A
failed score looks the same from the outside, so the strategies' failures
(:class:`~stonks.strategies.soft_fail.ScoreFailure`) travel with the book,
and a position nobody could judge today is held: no order made from the
signals reduces it. Buying more of it, risk rules, protective stops, halts
and a flatten window still act, because they come from somewhere else. A
strategy's own stop price still sells a name it could not score, because it
needs no score.

A position belongs to the strategies with a share in it. It is held when one
of them could not score it, or, while no strategy of the book is known to own
it, when any strategy of the book could not. The strategy that decides alone
(``single_winner``) judges every position, so it needs a score for each one
it sells too.

What is held keeps its room. The other strategies decide as if it could go,
so their opening orders are cut to what the book has left (:func:`fit_openings`)
and a failure never takes the book past its own limits. In a book that splits
its capital, the part of a strategy that failed as a whole waits for it.

Pure: no database, no lake.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace

from stonks.core.types import Order, Portfolio
from stonks.strategies.soft_fail import ScoreFailure, is_price_exit

_EPS = 1e-12
#: An order cut to less than this part of itself is not sent.
_DUST = 1e-9


def unscored_holdings(
    portfolio: Portfolio,
    unscored: Mapping[str, ScoreFailure],
    owners: Mapping[str, Mapping[str, float]],
    strategies: Collection[str],
    *,
    decider: str | None = None,
    decided: Sequence[Order] = (),
) -> frozenset[str]:
    """The held tickers to keep, see the module doc. ``owners`` are each
    ticker's strategy shares and ``strategies`` the book's strategies, scored
    or not. ``decider`` is the one that decides alone. ``decided`` is what
    the strategies want to trade: a name one of them sells at its own stop
    price is let go, unless a strategy behind it failed as a whole."""
    if not unscored:
        return frozenset()
    known = {*strategies, *unscored}
    price_exits = {o.ticker for o in decided if is_price_exit(o)}
    keep: set[str] = set()
    for ticker, quantity in portfolio.positions.items():
        if abs(quantity) <= _EPS:
            continue
        judges = {sid for sid, share in owners.get(ticker, {}).items() if share and sid in known}
        judges = judges or set(unscored)
        if decider is not None:
            judges.add(decider)
        failures = [unscored[sid] for sid in judges if sid in unscored]
        failures = [failure for failure in failures if failure.covers(ticker)]
        if failures and (ticker not in price_exits or any(f.whole for f in failures)):
            keep.add(ticker)
    return frozenset(keep)


def without_closes(
    orders: Sequence[Order], positions: Mapping[str, float], keep: Collection[str]
) -> list[Order]:
    """``orders`` less the ones that go against a kept position: a sell of a
    long, a buy of a short."""
    return [o for o in orders if o.ticker not in keep or not _closes(o, positions)]


def still_held(
    keep: Collection[str], orders: Sequence[Order], positions: Mapping[str, float]
) -> list[str]:
    """``keep`` less what ``orders`` reduce all the same. A risk rule or a
    retired strategy's exit may, and then nobody is told it was held."""
    return sorted(set(keep) - {o.ticker for o in orders if _closes(o, positions)})


def _closes(order: Order, positions: Mapping[str, float]) -> bool:
    return (order.side == "buy") != (positions.get(order.ticker, 0.0) > 0)


def hold_targets(
    weights: Mapping[str, float],
    portfolio: Portfolio,
    prices: Mapping[str, float],
    keep: Collection[str],
    *,
    allow_short: bool = False,
) -> dict[str, float]:
    """``weights`` with each kept position targeted at what it weighs now at
    least, so no buy counts on its proceeds. A kept short in a long-only
    decision keeps no target (it would be negative there), only
    :func:`without_closes` holds it."""
    out = {t: float(w) for t, w in weights.items()}
    equity = portfolio.total_value(prices)
    if not equity > 0:
        return out
    for ticker in keep:
        now = portfolio.positions[ticker] * prices.get(ticker, 0.0) / equity
        if now > 0:
            out[ticker] = max(out.get(ticker, 0.0), now)
        elif now < 0 and allow_short:
            out[ticker] = min(out.get(ticker, 0.0), now)
    return out


def fit_openings(
    orders: Sequence[Order],
    portfolio: Portfolio,
    prices: Mapping[str, float],
    keep: Collection[str],
    *,
    limit: float,
    waiting: float = 0.0,
    net: tuple[float, float] = (-math.inf, math.inf),
) -> list[Order]:
    """``orders`` with what they open cut pro rata, so that the book after
    them stays inside its limits with the ``keep`` positions in it. Closes
    are never touched, so a failure sells nothing of the others.

    - The gross exposure is at most ``limit``.
    - ``waiting`` is the part of the capital of the strategies that failed as
      a whole. The others get no more than the rest of ``limit``, or what
      they have in the market already when that is more.
    - The net exposure stays in ``net``: the side that would take it out of
      there gives way."""
    equity = portfolio.total_value(prices)
    if not (keep or waiting > 0) or not equity > 0:
        return list(orders)

    def weight(ticker: str, quantity: float) -> float:
        return quantity * prices.get(ticker, 0.0) / equity

    weights = {t: weight(t, q) for t, q in portfolio.positions.items()}
    kept = sum(abs(weights.get(t, 0.0)) for t in keep)
    others = sum(abs(w) for w in weights.values()) - kept
    closing = _closing_parts(orders, portfolio.positions)
    closed = signed = longs = shorts = 0.0
    for order, close in zip(orders, closing, strict=True):
        sign = 1.0 if order.side == "buy" else -1.0
        closed += weight(order.ticker, close)
        signed += sign * weight(order.ticker, close)
        opened = weight(order.ticker, order.quantity - close)
        longs, shorts = (longs + opened, shorts) if sign > 0 else (longs, shorts + opened)
    if not longs + shorts > 0:
        return list(orders)
    room = min(limit - kept, max((1.0 - waiting) * limit, others)) - (others - closed)
    scale = min(max(room, 0.0) / (longs + shorts), 1.0)
    buys, sells = longs * scale, shorts * scale
    before = sum(weights.values()) + signed
    if before + buys - sells > net[1]:
        buys = min(max(net[1] - before + sells, 0.0), buys)
    elif before + buys - sells < net[0]:
        sells = min(max(before + buys - net[0], 0.0), sells)
    share = {"buy": buys / longs if longs else 1.0, "sell": sells / shorts if shorts else 1.0}
    out: list[Order] = []
    for order, close in zip(orders, closing, strict=True):
        quantity = close + (order.quantity - close) * share[order.side]
        if quantity >= order.quantity * (1.0 - _DUST):
            out.append(order)
        elif quantity > order.quantity * _DUST:
            out.append(replace(order, quantity=quantity))
    return out


def hold_decided(
    orders: Sequence[Order],
    portfolio: Portfolio,
    prices: Mapping[str, float],
    keep: Collection[str],
    *,
    limit: float = 1.0,
) -> list[Order]:
    """What a strategy decided for the whole book, with the ``keep``
    positions held: nothing goes against them, and what it opens fits beside
    them (:func:`fit_openings`). The book may be as large as the strategy
    planned it, or ``limit`` when that is more."""
    if not keep:
        return list(orders)
    after = dict(portfolio.positions)
    for order in orders:
        signed = order.quantity if order.side == "buy" else -order.quantity
        after[order.ticker] = after.get(order.ticker, 0.0) + signed
    equity = portfolio.total_value(prices)
    planned = sum(abs(q) * prices.get(t, 0.0) for t, q in after.items())
    return fit_openings(
        without_closes(orders, portfolio.positions, keep),
        portfolio,
        prices,
        keep,
        limit=max(limit, planned / equity) if equity > 0 else limit,
    )


def _closing_parts(orders: Sequence[Order], positions: Mapping[str, float]) -> list[float]:
    """How much of each order reduces a position, each order measured
    against what the ones before it leave."""
    running = dict(positions)
    out: list[float] = []
    for order in orders:
        sign = 1.0 if order.side == "buy" else -1.0
        held = running.get(order.ticker, 0.0)
        if order.position_effect is None:
            out.append(min(order.quantity, max(-sign * held, 0.0)))
        else:
            out.append(order.quantity if order.position_effect == "close" else 0.0)
        running[order.ticker] = held + sign * order.quantity
    return out
