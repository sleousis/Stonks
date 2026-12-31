"""The account data hook seam and its registry (see the package doc).

A hook names the tables of its area that hold a person's rows:

- ``personal``: ``(table, column)`` pairs deleted on erase and exported.
- ``kept``: ``(table, column)`` pairs kept under the pseudonymous id on
  erase (records a broker or a tax office may ask for, append-only logs)
  and exported.
- ``portfolio_text``: tables keyed by ``portfolio_id`` that hold what the
  person wrote on their own portfolios: deleted on erase and exported.

The default ``erase`` and ``export`` work from those names. A hook with
more to do (cancel working orders, keep a row but drop its secret, read
the lake) overrides them.
"""

from __future__ import annotations

import functools
from abc import ABC
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from stonks.core.discovery import discover_instances
from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

_log = get_logger("stonks.accounts.hooks")

Rows = list[dict[str, Any]]

#: Why a person's ways in end. ``mfa_reset``: an admin or the shell cleared
#: the second factor. ``mfa_recovered``: the person did, by email.
AccessReason = Literal["user_disabled", "deletion", "password_reset", "mfa_reset", "mfa_recovered"]
LakeFactory = Callable[[], AbstractContextManager["DuckDBLake"]]


class _Tables:
    """Table lookups shared by the erase and the export context."""

    state: SqliteState

    def has(self, table: str) -> bool:
        return bool(
            self.state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [table])
        )

    def columns(self, table: str) -> set[str]:
        return {r["name"] for r in self.state.sql(f"PRAGMA table_info('{table}')")}


@dataclass
class EraseContext(_Tables):
    """One erasure, inside its transaction."""

    state: SqliteState
    user_id: str
    #: The erasure's time, ISO-8601 UTC.
    now: str
    actor: str
    #: The folder of the state file (exports live under it).
    data_dir: Path | None = None
    #: Files and folders removed once the transaction has committed.
    files: list[Path] = field(default_factory=list)
    #: What a hook adds to the ``account.deleted`` audit row.
    details: dict[str, Any] = field(default_factory=dict)
    #: Writes a table refused, tried once more by :meth:`settle`.
    _refused: list[tuple[str, list[object], str]] = field(default_factory=list)

    def portfolios(self) -> list[Any]:
        """The person's portfolios (``id``, ``kind``)."""
        return self.state.sql(
            "SELECT id, kind FROM portfolios WHERE owner_id = ? ORDER BY id", [self.user_id]
        )

    def _guarded(self, query: str, params: list[object], table: str) -> bool:
        """Run one write in a savepoint. A missing table has nothing to
        write. A failed write (a row held by a reference, a trigger) is
        kept for :meth:`settle`, so the other hooks still run."""
        if not self.has(table):
            return True
        self.state.execute("SAVEPOINT erase_row")
        try:
            self.state.execute(query, params)
        except Exception as exc:
            self.state.execute("ROLLBACK TO erase_row")
            self.state.execute("RELEASE erase_row")
            _log.warning("account.erase_skipped", table=table, error_type=type(exc).__name__)
            self._refused.append((query, params, table))
            return False
        self.state.execute("RELEASE erase_row")
        return True

    def settle(self) -> list[str]:
        """Try each refused write once more, now that every hook ran and the
        rows that held it may be gone. Returns the tables that still refuse:
        the erasure does not stand while there is one."""
        again, self._refused = self._refused, []
        for query, params, table in again:
            self._guarded(query, params, table)
        return sorted({table for _, _, table in self._refused})

    def delete(self, table: str, where: str, params: list[object]) -> bool:
        return self._guarded(f"DELETE FROM {table} WHERE {where}", params, table)

    def update(self, table: str, sets: str, where: str, params: list[object]) -> bool:
        return self._guarded(f"UPDATE {table} SET {sets} WHERE {where}", params, table)


@dataclass
class ExportContext(_Tables):
    """One export: the state file, and the lake when the caller has one."""

    state: SqliteState
    user_id: str
    lake: LakeFactory | None = None
    #: Every table some hook names (the portfolio sweep skips them).
    claimed: frozenset[str] = frozenset()

    def portfolio_ids(self) -> list[str]:
        return [
            r["id"]
            for r in self.state.sql(
                "SELECT id FROM portfolios WHERE owner_id = ? ORDER BY id", [self.user_id]
            )
        ]

    def rows(self, table: str, where: str, params: list[object]) -> Rows:
        if not self.has(table):
            return []
        return [dict(r) for r in self.state.sql(f"SELECT * FROM {table} WHERE {where}", params)]

    def by_portfolio(self, table: str) -> Rows:
        ids = self.portfolio_ids()
        if not ids or not self.has(table) or "portfolio_id" not in self.columns(table):
            return []
        marks = ", ".join("?" for _ in ids)
        return self.rows(table, f"portfolio_id IN ({marks})", list(ids))


class AccountDataHook(ABC):
    """One area's part in deleting and exporting a person's data."""

    #: The area's name (unique): the registry key and the audit detail.
    area: ClassVar[str]
    #: Order in an erasure (lower first). Follows go off and working
    #: orders are cancelled before anything is deleted.
    order: ClassVar[int] = 50
    personal: ClassVar[tuple[tuple[str, str], ...]] = ()
    kept: ClassVar[tuple[tuple[str, str], ...]] = ()
    portfolio_text: ClassVar[tuple[str, ...]] = ()
    #: Tables the hook handles in its own code, beyond the three above.
    handles: ClassVar[tuple[str, ...]] = ()

    def tables(self) -> set[str]:
        """Every table this hook answers for."""
        names = {t for t, _ in self.personal} | {t for t, _ in self.kept}
        return names | set(self.portfolio_text) | set(self.handles)

    def stop(self, ctx: EraseContext) -> None:  # noqa: B027 (most areas have nothing to stop)
        """What goes off at once when a person asks to delete the account,
        before the days in which a sign-in still cancels it
        (:mod:`stonks.accounts.deletion`). It must keep what the person
        wrote. An erasure runs every hook's ``stop`` first too."""

    def end_access(self, ctx: EraseContext, reason: AccessReason) -> None:  # noqa: B027
        """End the ways into the account this area holds, as far as
        ``reason`` asks (:func:`stonks.accounts.access.end_access`). A
        deletion runs it right after every ``stop``."""

    def erase(self, ctx: EraseContext) -> None:
        for table, column in self.personal:
            ctx.delete(table, f"{column} = ?", [ctx.user_id])
        for row in ctx.portfolios():
            for table in self.portfolio_text:
                ctx.delete(table, "portfolio_id = ?", [row["id"]])

    def discard(self, ctx: EraseContext) -> None:
        """What goes with an account that was never used, whose ``users``
        row is deleted too (:meth:`stonks.signup.service.SignupService.purge_unverified`).
        Only the person's own rows: nothing here acts on what others made.
        A kept row that names the account must go as well."""
        for table, column in self.personal:
            ctx.delete(table, f"{column} = ?", [ctx.user_id])

    def export(self, ctx: ExportContext) -> dict[str, Rows]:
        out: dict[str, Rows] = {}
        for table, column in (*self.personal, *self.kept):
            out[table] = ctx.rows(table, f"{column} = ?", [ctx.user_id])
        for table in self.portfolio_text:
            out[table] = ctx.by_portfolio(table)
        return out


@functools.cache
def account_hooks() -> tuple[AccountDataHook, ...]:
    """Every hook in ``stonks.accounts.hooks``, in erase order."""
    found = discover_instances(
        "stonks.accounts.hooks", AccountDataHook, "area", what="account data hook"
    )
    return tuple(sorted(found.values(), key=lambda h: (h.order, h.area)))


def claimed_tables(hooks: Iterable[AccountDataHook]) -> frozenset[str]:
    return frozenset(t for h in hooks for t in h.tables())
