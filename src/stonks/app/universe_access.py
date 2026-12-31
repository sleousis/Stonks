"""Who may see and change a stored universe (REQ-UNIV-SET-23, -18).

- A new universe belongs to the person who made it and is private to them.
- One switch shares it with everyone, read only (Owner UNIV1: no named
  groups). Only its owner or an admin may change it, share it or delete it.
- The universe the production tick trades is readable by every signed-in
  person, whatever its switch. So is one an active strategy or an enabled
  subscription names (:mod:`stonks.universes.usage`).
- Every reader asks here: the universe routes, the lab, the sweep, factor
  values and tear sheets, screens, screen alerts and rule universes. A
  universe a person may not see answers like one that does not exist.
- A universe with no owner row (stored before ownership existed, or by a
  path that names no person) is readable by everyone and belongs to the
  admins: only an admin may change, share or delete it, so a person who
  just signed up cannot rewrite a list others rely on (REQ-UNIV-SET-17).
  An admin who turns its switch becomes its owner. The shell records its
  own admin as the owner of a universe it makes.
- The newest change of each universe, who and when, is in
  ``universe_changes`` and on the view.
- Every change to a definition writes an append-only audit row with the
  actor, the old and the new spec. Only a change to the trading universe
  also needs a reason (Owner UNIV2).

Rows live in the state database (``universe_access``), so a share change
never waits for the lake writer.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from stonks.accounts import Role
from stonks.accounts.audit import AuditLog
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, SaidError, ValidationError
from stonks.auth import Permission, require
from stonks.auth.errors import PermissionDenied
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK, today
from stonks.production.own_lists import own_universe
from stonks.store.state import SqliteState
from stonks.universes import UniverseDefinition
from stonks.universes.store import UniverseStore
from stonks.universes.usage import confirmed_lists, open_universes

#: Shortest reason a trading-universe change takes.
MIN_REASON = 3

#: Audit actions that change a universe itself. A refresh or a fill only
#: brings its members or prices up to date.
CHANGES = frozenset(
    {"universe.created", "universe.updated", "universe.shared", "universe.unshared"}
)

#: Who a change nobody asked for by name is audited under (a scheduled
#: refresh, an older job without an actor).
SYSTEM_ACTOR = "system"


def actor_of(principal: Principal | None) -> str:
    """The audit actor: ``user:<id>`` for a person (what the audit log page
    filters on), else :data:`SYSTEM_ACTOR`."""
    return principal.actor if principal is not None else SYSTEM_ACTOR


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
        return self._readable_by(principal.user_id, universe_id, rows)

    def _readable_by(
        self,
        user_id: str,
        universe_id: str,
        rows: Mapping[str, tuple[str, bool]] | None = None,
        opened: set[str] | None = None,
    ) -> bool:
        row = (self.rows() if rows is None else rows).get(universe_id)
        if row is None or row[1] or row[0] == user_id:
            return True
        return universe_id in (self.open_ids() if opened is None else opened)

    def is_private(self, universe_id: str) -> bool:
        """Whether its owner keeps it to themselves. The universe the tick
        trades is everybody's, whatever its switch."""
        row = self.rows().get(universe_id)
        return row is not None and not row[1] and universe_id != self.trading_universe()

    def owner_of(self, universe_id: str) -> str | None:
        row = self.rows().get(universe_id)
        return None if row is None else row[0]

    def open_ids(self) -> set[str]:
        """The universes everyone may read whatever their switch: the one
        the tick trades, and the ones an active strategy or an enabled
        subscription names."""
        with self._ctx.state() as state:
            opened = open_universes(state, self._ctx.settings.registry.artifacts_dir)
        trading = self.trading_universe()
        return opened | {trading} if trading else opened

    def visible_ids(self, principal: Principal | None, ids: list[str]) -> list[str]:
        if principal is None or principal.role == Role.ADMIN:
            return list(ids)
        rows, opened = self.rows(), self.open_ids()
        return [i for i in ids if self._readable_by(principal.user_id, i, rows, opened)]

    def check_read(self, principal: Principal | None, universe_id: str) -> None:
        """404 for a universe the person may not see, as if it did not exist."""
        if not self.can_read(principal, universe_id):
            raise NotFoundError(f"no universe {universe_id!r}")

    def check_user(self, user_id: str | None, universe_id: str) -> None:
        """:meth:`check_read` for work known by its owner's id (a lab job, a
        screen alert). ``None`` and services act for the system."""
        if user_id is None:
            return
        with self._ctx.state() as state:
            person = state.sql("SELECT role, kind FROM users WHERE id = ?", [user_id])
        if person and (person[0]["kind"] != "human" or person[0]["role"] == Role.ADMIN):
            return
        if not self._readable_by(user_id, universe_id):
            raise NotFoundError(f"no universe {universe_id!r}")

    def check_follow(self, principal: Principal | None, strategy_id: str) -> None:
        """A strategy that chooses from a list the person may not see cannot
        be followed, unless the list's owner opened it with that strategy
        (REQ-FLOW-SAFE-4)."""
        named = self._unopened_list(strategy_id)
        if named is not None:
            self.check_read(principal, named)

    def _unopened_list(self, strategy_id: str) -> str | None:
        """The stored list a registered strategy chooses from, unless its
        owner opened it to everyone with that strategy."""
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT class_path, params_json, status FROM strategies WHERE id = ?",
                [strategy_id],
            )
            if not rows:
                return None  # the caller says so
            named = own_universe(rows[0]["class_path"], json.loads(rows[0]["params_json"] or "{}"))
            if named is None:
                return None
            opened = confirmed_lists(state, {strategy_id: (rows[0]["status"], named)})
        return None if opened else named

    def check_strategy(self, user_id: str | None, ref: Any, *, registers: bool = False) -> None:
        """The rules of a strategy sent to a test may carry any universe id.
        One the person may not read is a 404 here too, or the names a test
        trades would give the list away (REQ-FLOW-SAFE-4). A run that
        ``registers`` puts no private list on trial: that takes the yes only
        the Studio asks for."""
        if getattr(ref, "strategy_id", None) is not None:
            named = self._unopened_list(ref.strategy_id)
        elif getattr(ref, "class_path", None) is not None:
            named = own_universe(ref.class_path, ref.params or {})
        else:
            return
        if named is None:
            return
        self.check_usable(user_id, named)
        if registers:
            self.refuse_unconfirmed(named)
            self.refuse_huge(named)

    def refuse_unconfirmed(self, universe_id: str | None) -> None:
        """A lab run cannot ask whether everyone may see a private list."""
        if universe_id is not None and self.is_private(universe_id):
            raise SaidError(
                "This strategy chooses from your private list, and everyone could see it once it "
                "is on trial. Run the lab without putting it on trial, then say yes to that under "
                "Put on trial.",
                "Η στρατηγική επιλέγει από την ιδιωτική σας λίστα, και όλοι θα μπορούσαν να τη "
                "δουν μόλις μπει σε δοκιμή. Τρέξτε το εργαστήριο χωρίς αυτό και "
                "μετά δώστε την έγκρισή σας εκεί που μπαίνει σε δοκιμή.",
            )

    def refuse_huge(self, universe_id: str | None) -> None:
        """Everyone's daily trading run scores the names of a strategy on
        trial, so its list is no longer than a test may read."""
        if universe_id is None:
            return
        most = self._ctx.settings.lab.limits.max_tickers
        with self._ctx.lake() as lake:
            n = len(lake.members_as_of(universe_id, today(SYSTEM_CLOCK)))
        if n > most:
            raise SaidError(
                f"The list this strategy chooses from holds {n:,} names, and a strategy on trial "
                f"takes at most {most:,}. Choose a shorter list.",
                f"Η λίστα από την οποία επιλέγει αυτή η στρατηγική έχει {n} τίτλους, και μια "
                f"στρατηγική σε δοκιμή δέχεται το πολύ {most}. Επιλέξτε μικρότερη λίστα.",
            )

    def check_usable(self, user_id: str | None, universe_id: str) -> None:
        """:meth:`check_user`, and 404 as well when the universe does not
        exist: one answer for both, so it never tells a stranger that a
        private universe exists (REQ-QUAL-OPEN-18)."""
        self.check_user(user_id, universe_id)
        with self._ctx.lake() as lake:
            known = UniverseStore(lake).exists(universe_id) or universe_id in lake.universe_ids()
        if not known:
            raise NotFoundError(f"no universe {universe_id!r}")

    def check_base(self, definition: UniverseDefinition) -> None:
        """Refuse to refresh a rule universe that starts from a universe its
        owner may no longer read: the members would give it away."""
        base = definition.spec.get("universe_id")
        owner = self.rows().get(definition.id)
        if not isinstance(base, str) or owner is None:
            return
        try:
            self.check_user(owner[0], base)
        except NotFoundError:
            raise ValueError(
                f"This rule starts from the universe {base!r}, which its owner cannot read. "
                "Pick another one, or ask for it to be shared."
            ) from None

    def check_edit(self, principal: Principal | None, universe_id: str) -> None:
        """Only the owner or an admin changes an owned universe, and only an
        admin one with no owner."""
        self.check_read(principal, universe_id)
        if principal is None or principal.role == Role.ADMIN:
            return
        row = self.rows().get(universe_id)
        if row is None:
            raise PermissionDenied(
                f"universe {universe_id!r} has no owner, so it belongs to the admins; "
                "only an admin may change it. Make your own copy to change the list"
            )
        if row[0] != principal.user_id:
            raise PermissionDenied(
                f"universe {universe_id!r} belongs to someone else; only its owner or an "
                "admin may change it"
            )

    def describe(self, principal: Principal | None, universe_id: str) -> dict[str, Any]:
        """The fields a view shows: the owner and the last change by name,
        shared, trading, open_to_all, mine, can_edit."""
        return self._describe(
            principal, universe_id, self.rows(), self.open_ids(), self._changes(), self._names()
        )

    def describe_all(
        self, principal: Principal | None, ids: list[str]
    ) -> dict[str, dict[str, Any]]:
        """:meth:`describe` for each id the person may see, with one read."""
        rows, opened = self.rows(), self.open_ids()
        changes, names = self._changes(), self._names()
        everything = principal is None or principal.role == Role.ADMIN
        return {
            i: self._describe(principal, i, rows, opened, changes, names)
            for i in ids
            if everything or self._readable_by(principal.user_id, i, rows, opened)  # type: ignore[union-attr]
        }

    def _describe(
        self,
        principal: Principal | None,
        universe_id: str,
        rows: Mapping[str, tuple[str, bool]],
        opened: set[str],
        changes: Mapping[str, tuple[str, str]],
        names: Mapping[str, str],
    ) -> dict[str, Any]:
        row = rows.get(universe_id)
        actor, changed_at = changes.get(universe_id, (None, None))
        return {
            "owner_id": row[0] if row else None,
            "owner_name": names.get(row[0]) if row else None,
            "changed_by": names.get(actor.removeprefix("user:")) if actor else None,
            "changed_at": changed_at,
            "can_edit": principal is None
            or principal.role == Role.ADMIN
            or bool(row and row[0] == principal.user_id),
            "shared": True if row is None else row[1],
            "trading": universe_id == self.trading_universe(),
            "open_to_all": universe_id in opened,
            "mine": bool(row and principal is not None and row[0] == principal.user_id),
        }

    def _changes(self) -> dict[str, tuple[str, str]]:
        """``{universe_id: (actor, at)}``: the newest change of each."""
        with self._ctx.state() as state:
            found = state.sql("SELECT universe_id, changed_by, changed_at FROM universe_changes")
        return {r["universe_id"]: (r["changed_by"], r["changed_at"]) for r in found}

    def _names(self) -> dict[str, str]:
        """Display names of everyone who owns or last changed a universe."""
        with self._ctx.state() as state:
            found = state.sql(
                "SELECT id, display_name FROM users WHERE id IN"
                " (SELECT owner_id FROM universe_access) OR 'user:' || id IN"
                " (SELECT changed_by FROM universe_changes)"
            )
        return {r["id"]: r["display_name"] for r in found}

    # ---- writes -------------------------------------------------------------

    def check_trading(self, principal: Principal | None, universe_id: str) -> None:
        """The trading universe decides what every book buys. Changing it is
        an admin setting, so changing its definition is admin work too."""
        if principal is not None and universe_id == self.trading_universe():
            require(principal, Permission.UNIVERSE_ADMIN)

    def check_reason(self, universe_id: str, reason: str | None) -> str | None:
        """A change to the trading universe needs a reason; others do not."""
        text = (reason or "").strip() or None
        if universe_id == self.trading_universe() and (text is None or len(text) < MIN_REASON):
            raise ValidationError(
                f"{universe_id!r} is the universe the daily trading run trades; say why you change it"
            )
        return text

    def claim(self, principal: Principal | None, universe_id: str, *, shared: bool = False) -> None:
        """Record the creator as owner, private unless ``shared``."""
        if principal is None:
            return
        now = self._clock().isoformat()
        with self._ctx.state() as state:
            state.execute(
                "INSERT OR REPLACE INTO universe_access (universe_id, owner_id, shared,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                [universe_id, principal.user_id, int(shared), now, now],
            )

    def forget(self, universe_id: str) -> None:
        with self._ctx.state() as state:
            state.execute("DELETE FROM universe_access WHERE universe_id = ?", [universe_id])
            state.execute("DELETE FROM universe_changes WHERE universe_id = ?", [universe_id])

    def set_shared(self, principal: Principal, universe_id: str, shared: bool) -> None:
        self.check_edit(principal, universe_id)
        now = self._clock().isoformat()
        with self._ctx.state() as state, state.transaction():
            row = state.sql(
                "SELECT owner_id FROM universe_access WHERE universe_id = ?", [universe_id]
            )
            if not row:
                # a universe with no owner: only an admin gets here (check_edit),
                # and that admin becomes its owner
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
            self._write(
                state,
                actor_of(principal),
                "universe.shared" if shared else "universe.unshared",
                universe_id,
                {},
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
        details: dict[str, Any] = {}
        if old is not None:
            details["old"] = old
        if new is not None:
            details["new"] = new
        if reason:
            details["reason"] = reason
        self.record(principal, action, universe_id, details)

    def record(
        self,
        principal: Principal | None,
        action: str,
        universe_id: str,
        details: Mapping[str, Any],
    ) -> None:
        """One audit row on ``universe_id`` with ready-made ``details``."""
        with self._ctx.state() as state, state.transaction():
            self._write(state, actor_of(principal), action, universe_id, details)

    def _write(
        self,
        state: SqliteState,
        actor: str,
        action: str,
        universe_id: str,
        details: Mapping[str, Any],
    ) -> None:
        AuditLog(state).record(actor, action, "universe", universe_id, details=details)
        if action in CHANGES:
            state.execute(
                "INSERT OR REPLACE INTO universe_changes (universe_id, changed_by, changed_at)"
                " VALUES (?, ?, ?)",
                [universe_id, actor, self._clock().isoformat()],
            )
