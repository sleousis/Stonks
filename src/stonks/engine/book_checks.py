"""Checks the engine runs on its books before it starts (owner decisions
of 2026-12-06).

- **Delayed quotes stay off real money** (ADV5, REQ-ADV-IRISK-8).
  ``[streaming] accept_delayed_quotes = true`` builds bars from quotes
  about 15 minutes old. That is allowed for paper books, which then carry
  the delayed-data label, and refused when any engine book trades real
  money: its portfolio stands at a real-money stage, or its broker is a
  live IBKR gateway.
- **One sleeve owns each ticker** (ADV10, REQ-ADV-ENGINE-14). An engine
  book may share its portfolio with the daily trading run. Then the book
  names its tickers (``[[engine.books]] tickers``): the book owns them,
  and the daily trading run leaves them alone in that portfolio. A shared
  portfolio whose engine book names no tickers has no owner for the
  overlap, so the engine refuses to start.

Both raise :class:`EngineBookError` with a plain sentence. The checks read
the state DB only.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from stonks.store.state import SqliteState

#: Follow modes in which the daily trading run trades a portfolio.
DAILY_TRADING_MODES: tuple[str, ...] = ("paper", "approve", "auto")


class EngineBookError(ValueError):
    """An engine book setup the engine refuses to start with."""


def real_money_portfolios(state: SqliteState, portfolio_ids: Iterable[str]) -> list[str]:
    """The portfolios among ``portfolio_ids`` at a real-money stage."""
    from stonks.production.live.stages import REAL_MONEY, get_stage

    return sorted({p for p in portfolio_ids if get_stage(state, p) in REAL_MONEY})


def check_delayed_quotes(
    accept_delayed: bool,
    state: SqliteState,
    books: Sequence[Any],
    *,
    real_money_brokers: Iterable[str] = (),
) -> bool:
    """Refuse delayed quotes when a book trades real money. ``books`` carry
    ``id`` and ``portfolio_id``. ``real_money_brokers``: ids of books whose
    broker trades real money. Returns whether the books run on delayed
    data (the label the status shows)."""
    if not accept_delayed:
        return False
    live = set(real_money_portfolios(state, (b.portfolio_id for b in books)))
    brokers = set(real_money_brokers)
    refused = sorted(b.id for b in books if b.portfolio_id in live or b.id in brokers)
    if refused:
        raise EngineBookError(
            "delayed quotes are refused for real-money engine books: "
            f"{', '.join(refused)}. Turn off [streaming] accept_delayed_quotes, or keep "
            "these books on paper."
        )
    return True


def daily_portfolios(state: SqliteState, portfolio_ids: Iterable[str]) -> set[str]:
    """Portfolios among ``portfolio_ids`` the daily trading run trades: an
    enabled, unpaused follow in paper, approve or auto mode."""
    wanted = sorted(set(portfolio_ids))
    if not wanted:
        return set()
    marks = ",".join("?" for _ in wanted)
    modes = ",".join("?" for _ in DAILY_TRADING_MODES)
    rows = state.sql(
        f"SELECT DISTINCT portfolio_id FROM subscriptions WHERE portfolio_id IN ({marks})"
        f" AND enabled = 1 AND mode IN ({modes}) AND paused_reason IS NULL",
        [*wanted, *DAILY_TRADING_MODES],
    )
    return {r["portfolio_id"] for r in rows}


def check_sleeves(state: SqliteState, books: Sequence[Any]) -> dict[str, frozenset[str]]:
    """Refuse a portfolio shared with the daily trading run whose engine
    book names no tickers. ``books`` carry ``id``, ``portfolio_id`` and
    ``tickers``. Returns the engine sleeve of each shared portfolio."""
    shared = daily_portfolios(state, (b.portfolio_id for b in books))
    missing = sorted(b.id for b in books if b.portfolio_id in shared and not b.tickers)
    if missing:
        raise EngineBookError(
            "these engine books share their portfolio with the daily trading run but name "
            f"no tickers: {', '.join(missing)}. List the tickers each book owns "
            "([[engine.books]] tickers), so every ticker has one owner."
        )
    return {b.portfolio_id: frozenset(b.tickers) for b in books if b.portfolio_id in shared}


def engine_sleeves(engine: Any) -> dict[str, frozenset[str]]:
    """The tickers each engine book owns in its portfolio, from ``[engine]``
    (none while the engine is off). The daily trading run leaves them
    alone in that portfolio."""
    if not getattr(engine, "enabled", False):
        return {}
    return {b.portfolio_id: frozenset(b.tickers) for b in engine.books if b.tickers}
