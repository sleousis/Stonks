"""Who may see and change a stored universe (REQ-UNIV-SET-23, -18).

- A new universe belongs to the person who made it and is private to them.
- One switch shares it with everyone, read only (Owner UNIV1: no named
  groups). Only its owner or an admin may change it, share it or delete it.
- The universe the production tick trades is readable by every signed-in
  person, whatever its switch.
- A universe stored before ownership existed has no owner row and stays
  readable and editable as before.
- Every change to a definition writes an append-only audit row with the
  actor, the old and the new spec. Only a change to the trading universe
  also needs a reason (Owner UNIV2).

Rows live in the state database (``universe_access``), so a share change
never waits for the lake writer.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from stonks.accounts import Role
from stonks.accounts.audit import AuditLog
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, ValidationError
from stonks.auth.errors import PermissionDenied
from stonks.auth.principal import Principal

#: Shortest reason a trading-universe change takes.
MIN_REASON = 3


def _utcnow() -> datetime:
    return datetime.now(UTC)


class UniverseAccess:
    def __init__(self, context: AppContext, *, clock: Callable[[], datetime] = _utcnow) -> None:
        self._ctx = context
        self._clock = clock

    # ---- reads --------------------------------------------------------------

    def trading_universe(self) -> str | None:
        universe = self._ctx.settings.production.universe
        return universe if isinstance(universe, str) else None

    def rows(self) -> dict[str, tuple[str, bool]]:
        """``{universe_id: (owner_id, shared)}`` for universes with an owner."""
        with self._ctx.state() as state:
            found = state.sql("SELECT universe_id, owner_id, shared FROM universe_access")
        return {r["universe_id"]: (r["owner_id"], bool(r["shared"])) for r in found}

    def can_read(
        self,
        principal: Principal | None,
        universe_id: str,
        rows: Mapping[str, tuple[str, bool]] | None = None,
    ) -> bool:
        if principal is None or principal.role == Role.ADMIN:
            return True
        row = (self.rows() if rows is None else rows).get(universe_id)
        if row is None or row[1] or row[0] == principal.user_id:
            return True
        return universe_id == self.trading_universe()

    def visible_ids(self, principal: Principal | None, ids: list[str]) -> list[str]:
        rows = self.rows()
        return [i for i in ids if self.can_read(principal, i, rows)]

    def check_read(self, principal: Principal | None, universe_id: str) -> None:
        """404 for a universe the person may not see, as if it did not exist."""
        if not self.can_read(principal, universe_id):
            raise NotFoundError(f"no universe {universe_id!r}")

    def check_usable(self, owner_id: str | None, universe_id: str) -> None:
        """404 unless the universe exists and ``owner_id`` may see it, for a
        request that names only its owner (a lab, factor or screen job). Both
        cases get one answer, so it never tells a stranger that a private
        universe exists (REQ-QUAL-OPEN-18). ``None`` is the system itself."""
        from stonks.universes.store import UniverseStore

        known = owner_id is None or self._owner_can_read(owner_id, universe_id)
        if known:
            with self._ctx.lake() as lake:
                known = UniverseStore(lake).exists(universe_id) or (
                    universe_id in lake.universe_ids()
                )
        if not known:
            raise NotFoundError(f"no universe {universe_id!r}")

    def _owner_can_read(self, owner_id: str, universe_id: str) -> bool:
        row = self.rows().get(universe_id)
        if row is None or row[1] or row[0] == owner_id:
            return True
        if universe_id == self.trading_universe():
            return True
        with self._ctx.state() as state:
            found = state.sql("SELECT role FROM users WHERE id = ?", [owner_id])
        return bool(found) and found[0]["role"] == Role.ADMIN

    def check_edit(self, principal: Principal | None, universe_id: str) -> None:
        """Only the owner or an admin changes an owned universe."""
        self.check_read(principal, universe_id)
        if principal is None or principal.role == Role.ADMIN:
            return
        row = self.rows().get(universe_id)
        if row is not None and row[0] != principal.user_id:
            raise PermissionDenied(
                f"universe {universe_id!r} belongs to someone else; only its owner or an "
                "admin may change it"
            )

    def describe(self, principal: Principal | None, universe_id: str) -> dict[str, Any]:
        """The fields a view shows: owner, shared, trading, mine."""
        row = self.rows().get(universe_id)
        return {
            "owner_id": row[0] if row else None,
            "shared": True if row is None else row[1],
            "trading": universe_id == self.trading_universe(),
            "mine": bool(row and principal is not None and row[0] == principal.user_id),
        }

    # ---- writes -------------------------------------------------------------

    def check_reason(self, universe_id: str, reason: str | None) -> str | None:
        """A change to the trading universe needs a reason; others do not."""
        text = (reason or "").strip() or None
        if universe_id == self.trading_universe() and (text is None or len(text) < MIN_REASON):
            raise ValidationError(
                f"{universe_id!r} is the universe the daily trading run trades; say why you change it"
            )
        return text

    def claim(self, principal: Principal | None, universe_id: str) -> None:
        """Record the creator as owner, private by default."""
        if principal is None:
            return
        now = self._clock().isoformat()
        with self._ctx.state() as state:
            state.execute(
                "INSERT OR REPLACE INTO universe_access (universe_id, owner_id, shared,"
                " created_at, updated_at) VALUES (?, ?, 0, ?, ?)",
                [universe_id, principal.user_id, now, now],
            )

    def forget(self, universe_id: str) -> None:
        with self._ctx.state() as state:
            state.execute("DELETE FROM universe_access WHERE universe_id = ?", [universe_id])

    def set_shared(self, principal: Principal, universe_id: str, shared: bool) -> None:
        self.check_edit(principal, universe_id)
        now = self._clock().isoformat()
        with self._ctx.state() as state, state.transaction():
            row = state.sql(
                "SELECT owner_id FROM universe_access WHERE universe_id = ?", [universe_id]
            )
            if not row:
                # an older universe: whoever shares or unshares it first owns it
                state.execute(
                    "INSERT INTO universe_access (universe_id, owner_id, shared, created_at,"
                    " updated_at) VALUES (?, ?, ?, ?, ?)",
                    [universe_id, principal.user_id, int(shared), now, now],
                )
            else:
                state.execute(
                    "UPDATE universe_access SET shared = ?, updated_at = ? WHERE universe_id = ?",
                    [int(shared), now, universe_id],
                )
            AuditLog(state).record(
                principal.user_id,
                "universe.shared" if shared else "universe.unshared",
                "universe",
                universe_id,
            )

    def audit(
        self,
        principal: Principal | None,
        action: str,
        universe_id: str,
        *,
        old: Any = None,
        new: Any = None,
        reason: str | None = None,
    ) -> None:
        """One append-only row per change (REQ-UNIV-SET-18)."""
        actor = principal.user_id if principal is not None else "system"
        details: dict[str, Any] = {}
        if old is not None:
            details["old"] = old
        if new is not None:
            details["new"] = new
        if reason:
            details["reason"] = reason
        with self._ctx.state() as state:
            AuditLog(state).record(actor, action, "universe", universe_id, details=details)
