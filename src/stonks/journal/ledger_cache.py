"""A process cache of built ledgers (REQ-BOOKS-PERF-3).

Building a book's ledger reads every fill, order, synced or imported trade
and applied corporate action of the portfolio. For a book of 50,000 fills
that is most of a journal read, so the ledger is kept until something it
is built from changes: a new or removed fill, an order placed or updated,
a broker sync or a CSV import (or its undo, a holdings export included),
or a corporate action. The
check is one small query of counts and highest ids, so a stale ledger is
never served.

The trades built from a ledger are kept beside it for a minute
(:class:`TradeCache`), while the ledger, the bars and the marks they were
built from are the same.

Each cache holds a few books (least recently used first out) and is safe
to share between request threads.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from stonks.journal.trips import JournalTrade, Ledger, load_ledger

if TYPE_CHECKING:
    from stonks.store.state import SqliteState

#: Books kept at once.
MAX_BOOKS = 16
#: How long built trades are kept: an open trade's holding time grows.
KEEP_TRADES = timedelta(seconds=60)

_FINGERPRINT_SQL = (
    "SELECT"
    # a broker can correct the fee of a fill it already reported
    " (SELECT COUNT(*) || ':' || IFNULL(MAX(id), 0) || ':' || TOTAL(fee) FROM fills) AS fills,"
    " (SELECT COUNT(*) || ':' || IFNULL(MAX(updated_at), '') FROM orders) AS orders,"
    " (SELECT COUNT(*) || ':' || IFNULL(MAX(id), 0) || ':' || COUNT(ticker)"
    "  FROM broker_activities) AS outside,"
    " (SELECT COUNT(*) FROM corporate_action_ledger) AS actions,"
    # practice fills come and go with the stage
    " (SELECT COUNT(*) FROM live_stage_changes) AS stages,"
    # a holdings export, its undo and a symbol mapped on its lines
    " (SELECT COUNT(*) || ':' || COUNT(undone_at) FROM statement_imports"
    "  WHERE kind = 'holdings') || ':' ||"
    " (SELECT COUNT(*) || ':' || COUNT(ticker) FROM statement_import_holdings) AS holdings"
)


def fingerprint(state: SqliteState) -> str:
    """What a ledger is built from, in one string: it changes with every
    fill, order, synced or imported trade, corporate action and live stage."""
    row = state.sql(_FINGERPRINT_SQL)[0]
    keys = ("fills", "orders", "outside", "actions", "stages", "holdings")
    return "|".join(str(row[k]) for k in keys)


class LedgerCache:
    def __init__(
        self,
        *,
        max_books: int = MAX_BOOKS,
        loader: Callable[[SqliteState, str], Ledger] = load_ledger,
    ) -> None:
        self._max = max_books
        self._loader = loader
        self._lock = threading.Lock()
        self._books: OrderedDict[tuple[str, str], tuple[str, Ledger]] = OrderedDict()
        #: Ledgers built, for tests and the benchmark.
        self.builds = 0

    def ledger(self, state: SqliteState, scope: str, portfolio_id: str) -> Ledger:
        """``portfolio_id``'s ledger in the state file ``scope`` (its path),
        built again only when :func:`fingerprint` moved."""
        key = (scope, portfolio_id)
        mark = fingerprint(state)
        with self._lock:
            hit = self._books.get(key)
            if hit is not None and hit[0] == mark:
                self._books.move_to_end(key)
                return hit[1]
        built = self._loader(state, portfolio_id)
        with self._lock:
            self.builds += 1
            self._books[key] = (mark, built)
            self._books.move_to_end(key)
            while len(self._books) > self._max:
                self._books.popitem(last=False)
        return built

    def clear(self) -> None:
        with self._lock:
            self._books.clear()


@dataclass(frozen=True)
class _Trades:
    ledger: Ledger
    basis: tuple[object, ...]
    built_at: datetime
    trades: tuple[JournalTrade, ...]


class TradeCache:
    """The trades of a few books, for :data:`KEEP_TRADES`."""

    def __init__(self, *, max_books: int = MAX_BOOKS) -> None:
        self._max = max_books
        self._lock = threading.Lock()
        self._books: OrderedDict[Hashable, _Trades] = OrderedDict()
        #: Books of trades built, for tests.
        self.builds = 0

    def trades(
        self,
        key: Hashable,
        ledger: Ledger,
        basis: tuple[object, ...],
        now: datetime,
        build: Callable[[], list[JournalTrade]],
    ) -> list[JournalTrade]:
        """``build()``, or what it gave under a minute before ``now`` on the
        same day from this very ``ledger`` (as :class:`LedgerCache` returns
        it) and an equal ``basis``: whatever else the trades are built from."""
        with self._lock:
            hit = self._books.get(key)
            if (
                hit is not None
                and hit.ledger is ledger
                and timedelta(0) <= now - hit.built_at < KEEP_TRADES
                and now.date() == hit.built_at.date()
                and hit.basis == basis
            ):
                self._books.move_to_end(key)
                return list(hit.trades)
        built = build()
        with self._lock:
            self.builds += 1
            # a big book's trades take tens of megabytes: none outlives its use
            for old in [k for k, v in self._books.items() if now - v.built_at >= KEEP_TRADES]:
                del self._books[old]
            self._books[key] = _Trades(ledger, basis, now, tuple(built))
            self._books.move_to_end(key)
            while len(self._books) > self._max:
                self._books.popitem(last=False)
        return built

    def clear(self) -> None:
        with self._lock:
            self._books.clear()


#: The caches every journal read in this process shares.
LEDGERS = LedgerCache()
TRADES = TradeCache()
