"""Intraday portfolios people set up in the console (REQ-LEAD-INTRA-1).

A person puts one intraday strategy on one of their own paper portfolios
and picks its tickers, its session rules and a daily loss limit. The row
lives in ``intraday_books`` (state DB). :func:`with_stored_books` lays the
rows over ``[[engine.books]]`` wherever the console's setting overrides are
laid over the TOML, so the engine, the halts, the daily run and every page
read one list of books.

A stored book always trades the simulated broker. A book in the file wins
over a stored one on the same portfolio.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from stonks.core.clock import SYSTEM_CLOCK
from stonks.engine.sessions import SessionRules
from stonks.engine.settings import EngineBookSettings
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.engine.stored_books")


@dataclass(frozen=True)
class StoredBook:
    portfolio_id: str
    strategy_id: str
    tickers: tuple[str, ...]
    sessions: SessionRules
    loss_limit: float
    close_at_limit: bool
    initial_cash: float
    enabled: bool
    created_by: str
    created_at: str
    updated_at: str

    @property
    def id(self) -> str:
        """The engine book's id, stable for its portfolio."""
        return f"intraday-{self.portfolio_id}"

    def as_settings(self) -> EngineBookSettings:
        return EngineBookSettings(
            id=self.id,
            portfolio_id=self.portfolio_id,
            strategies=[f"{self.strategy_id}@{t}" for t in self.tickers],
            broker="simulated",
            initial_cash=self.initial_cash,
            sessions=self.sessions,
            tickers=list(self.tickers),
            loss_limit=self.loss_limit,
            close_at_limit=self.close_at_limit,
        )


def _row(r: sqlite3.Row) -> StoredBook:
    return StoredBook(
        portfolio_id=r["portfolio_id"],
        strategy_id=r["strategy_id"],
        tickers=tuple(json.loads(r["tickers_json"])),
        sessions=SessionRules.model_validate_json(r["sessions_json"]),
        loss_limit=float(r["loss_limit"]),
        close_at_limit=bool(r["close_at_limit"]),
        initial_cash=float(r["initial_cash"]),
        enabled=bool(r["enabled"]),
        created_by=r["created_by"],
        created_at=r["created_at"],
        updated_at=r["updated_at"],
    )


class StoredBooks:
    def __init__(self, state: SqliteState) -> None:
        self._state = state

    def get(self, portfolio_id: str) -> StoredBook | None:
        rows = self._state.sql(
            "SELECT * FROM intraday_books WHERE portfolio_id = ?", [portfolio_id]
        )
        return _row(rows[0]) if rows else None

    def running(self, source: str = "eodhd") -> list[StoredBook]:
        """The books to trade: turned on, on an active simulated portfolio
        of an active person who may use the live prices they trade on, which
        come from ``source`` (``[streaming] source``)."""
        from stonks.streaming.access import may_use_live

        rows = self._state.sql(
            "SELECT b.*, p.owner_id FROM intraday_books b JOIN portfolios p ON p.id = b.portfolio_id"
            " JOIN users u ON u.id = p.owner_id"
            " WHERE b.enabled = 1 AND p.status = 'active' AND p.kind = 'simulated'"
            " AND u.status = 'active' ORDER BY b.created_at, b.portfolio_id"
        )
        out: list[StoredBook] = []
        for r in rows:
            if not may_use_live(self._state, r["owner_id"], source):
                continue
            try:
                out.append(_row(r))
            except (ValueError, TypeError) as exc:  # one broken row stops no other book
                _log.warning(
                    "stored_books.unreadable", portfolio_id=r["portfolio_id"], error=str(exc)
                )
        return out

    def save(self, book: StoredBook) -> None:
        self._state.execute(
            "INSERT INTO intraday_books (portfolio_id, strategy_id, tickers_json, sessions_json,"
            " loss_limit, close_at_limit, initial_cash, enabled, created_by, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (portfolio_id) DO UPDATE SET strategy_id = excluded.strategy_id,"
            " tickers_json = excluded.tickers_json, sessions_json = excluded.sessions_json,"
            " loss_limit = excluded.loss_limit, close_at_limit = excluded.close_at_limit,"
            " enabled = excluded.enabled, updated_at = excluded.updated_at",
            [
                book.portfolio_id,
                book.strategy_id,
                json.dumps(list(book.tickers)),
                book.sessions.model_dump_json(),
                book.loss_limit,
                int(book.close_at_limit),
                book.initial_cash,
                int(book.enabled),
                book.created_by,
                book.created_at,
                book.updated_at,
            ],
        )

    def set_enabled(self, portfolio_id: str, enabled: bool) -> bool:
        cur = self._state.execute(
            "UPDATE intraday_books SET enabled = ?, updated_at = ? WHERE portfolio_id = ?",
            [int(enabled), SYSTEM_CLOCK.now().isoformat(), portfolio_id],
        )
        return bool(cur.rowcount)


def load_stored_books(state_path: Path | str, source: str = "eodhd") -> list[EngineBookSettings]:
    """The stored books to trade, or none when the state file does not
    exist yet (never creates it) or predates them."""
    path = Path(state_path)
    if str(path) == ":memory:" or not path.exists():
        return []
    with SqliteState(path) as state:
        return read_stored_books(state, source)


def read_stored_books(state: SqliteState, source: str = "eodhd") -> list[EngineBookSettings]:
    """:func:`load_stored_books` over an open state store."""
    try:
        stored = StoredBooks(state).running(source)
    except sqlite3.OperationalError as exc:  # before migration 171
        if "no such" not in str(exc):  # a busy file is not "none stored"
            raise
        return []
    out: list[EngineBookSettings] = []
    for book in stored:
        try:
            out.append(book.as_settings())
        except ValidationError as exc:  # one broken row stops no other book
            _log.warning("stored_books.invalid", portfolio_id=book.portfolio_id, error=str(exc))
    return out


def merge_books(settings: Any, stored: Iterable[EngineBookSettings]) -> Any:
    """``settings`` with ``stored`` added to ``engine.books``."""
    engine = settings.engine
    taken = {b.portfolio_id for b in engine.books}
    ids = {b.id for b in engine.books}
    extra = [b for b in stored if b.portfolio_id not in taken and b.id not in ids]
    if not extra:
        return settings
    try:
        rebuilt = type(engine).model_validate(
            {**engine.model_dump(), "books": [*engine.books, *extra]}
        )
    except ValidationError as exc:  # never takes the app down
        _log.warning("stored_books.refused", error=str(exc))
        return settings
    return settings.model_copy(update={"engine": rebuilt})


def with_stored_books(settings: Any) -> Any:
    """``settings`` with the console's intraday portfolios (for entry
    points that load the settings once)."""
    return merge_books(settings, load_stored_books(settings.state.path, settings.streaming.source))
