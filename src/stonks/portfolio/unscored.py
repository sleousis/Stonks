"""Hold what could not be scored.

A strategy sells a name it holds once it has no opinion on it any more. A
failed score looks the same from the outside, so the strategies' failures
(:class:`~stonks.strategies.soft_fail.ScoreFailure`) travel with the book,
and a position nobody could judge today is held: no order made from the
signals reduces it. Buying more of it, risk rules, protective stops, halts
and a flatten window still act, because they come from somewhere else.

A position belongs to the strategies with a share in it (the book's recorded
attribution). It is held when one of them could not score it, or, while no
strategy of the book is known to own it, when any strategy of the book could
not. The strategy that decides alone (``single_winner``) judges every
position, so it needs a score for each one it sells too.

Pure: no database, no lake.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence

from stonks.core.types import Order, Portfolio
from stonks.strategies.soft_fail import ScoreFailure

_EPS = 1e-12


def unscored_holdings(
    portfolio: Portfolio,
    unscored: Mapping[str, ScoreFailure],
    owners: Mapping[str, Mapping[str, float]],
    strategies: Collection[str],
    *,
    decider: str | None = None,
) -> frozenset[str]:
    """The held tickers to keep, see the module doc. ``owners`` are each
    ticker's strategy shares and ``strategies`` the book's strategies, scored
    or not. ``decider`` is the one that decides alone."""
    if not unscored:
        return frozenset()
    known = {*strategies, *unscored}
    keep: set[str] = set()
    for ticker, quantity in portfolio.positions.items():
        if abs(quantity) <= _EPS:
            continue
        judges = {sid for sid, share in owners.get(ticker, {}).items() if share and sid in known}
        judges = judges or set(unscored)
        if decider is not None:
            judges.add(decider)
        if any(sid in unscored and unscored[sid].covers(ticker) for sid in judges):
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
