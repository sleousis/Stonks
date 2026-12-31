"""Newer versions of a strategy (REQ-LEAD-LIB-7).

A registered strategy never changes (REQ-STRAT-REG-11), so a changed one goes
on trial as a strategy of its own. Its author links it to the one it was made
from. Then:

- everybody who follows the older one hears of it once, and reads on their
  follow what changed, in whole sentences;
- nobody is moved. A follower moves by their own action, to the version they
  were shown (:meth:`NewerVersions.move`).

A move never starts a trade with real money. An Alerts only or Paper follow
changes over in the same portfolio, with its own weight and limits. An Approve
each trade or Automatic follow stays as it is, and the newer version starts
beside it on Paper: it earns its own paper days and its own checklist. So does
one whose owner still has to say what happens to its positions.

A link needs one author for both strategies and an older strategy that was put
on trial first, so no stranger can point somebody's followers at their own
strategy, and links never go round in a circle.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field

from stonks.accounts.audit import AuditLog, iso_now
from stonks.accounts.models import Mode, Subscription
from stonks.accounts.retirement import stopped_follows
from stonks.accounts.subscriptions import SubscriptionRepository
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError
from stonks.app.serialize import UtcText
from stonks.app.strategy_access import author_ids, manages, require_manager
from stonks.app.strategy_names import strategy_names
from stonks.app.studio_flow import Text
from stonks.app.version_words import what_changed
from stonks.auth.principal import Principal
from stonks.logging import get_logger
from stonks.store.state import SqliteState

__all__ = [
    "FollowMove",
    "NewerVersion",
    "NewerVersions",
    "StrategyVersions",
    "VersionRef",
    "move_follow",
    "newer_version_of",
    "newest_versions",
]

_log = get_logger("stonks.app.newer_versions")

#: Changes listed on a follow. The rest are counted.
MAX_CHANGES = 12
#: Strategies the author can pick the older version from, the newest first.
MAX_CANDIDATES = 100

MoveKind = Literal["switch", "beside", "finish", "none"]


class VersionRef(BaseModel):
    strategy_id: str
    strategy_name: str
    status: str


class StrategyVersions(BaseModel):
    """``GET /api/strategies/{id}/version-links``."""

    strategy_id: str
    older: VersionRef | None = Field(description="The strategy this one is a newer version of.")
    newer: VersionRef | None = Field(
        description="The newest version of this strategy that is not retired."
    )
    can_link: bool = Field(description="You made it, or you are an admin.")
    candidates: list[VersionRef] = Field(
        default_factory=list[VersionRef],
        description="Strategies of the same author that may be the older version, newest first. "
        "Empty unless `can_link`.",
    )
    suggested: str | None = Field(
        default=None,
        description="The candidate whose Studio draft this one was copied from, when there is one.",
    )


class OlderVersionRequest(BaseModel):
    strategy_id: str = Field(min_length=1, max_length=128, description="The older version.")


class ChangeInWords(BaseModel):
    kind: Literal["added", "removed", "changed", "text"]
    text: Text


class NewerVersion(BaseModel):
    """The newer version of a strategy you follow, on the follow itself."""

    strategy_id: str
    strategy_name: str
    strategy_status: str
    linked_at: UtcText
    changes: list[ChangeInWords] | None = Field(
        description="What changed, at most 12. Empty: the same rules. Null: it could not be read."
    )
    n_changes: int = Field(description="Every change, also those not listed.")
    move: MoveKind = Field(
        description="What moving does. switch: this follow ends and the newer one starts in its "
        "place, in the same mode. beside: this follow stays and the newer one starts next to it "
        "on Paper. finish: you follow the newer one here already, so this follow ends. none: "
        "nothing to do from here."
    )


class MoveRequest(BaseModel):
    to: str = Field(
        min_length=1,
        max_length=128,
        description="The version you were shown. Refused (409) when a newer one came since.",
    )


@dataclass(frozen=True)
class FollowMove:
    #: The follow of the newer version.
    now: str
    #: The follow you moved from.
    left: str


# ---- the links -------------------------------------------------------------------


@dataclass(frozen=True)
class _Row:
    id: str
    status: str
    class_path: str
    params_json: str
    created_at: str

    @property
    def params(self) -> dict[str, Any]:
        return json.loads(self.params_json or "{}")


def _strategies(state: SqliteState, ids: Iterable[str]) -> dict[str, _Row]:
    wanted = sorted(set(ids))
    if not wanted:
        return {}
    marks = ",".join("?" * len(wanted))
    return {
        str(r["id"]): _Row(
            str(r["id"]), r["status"], r["class_path"], r["params_json"], r["created_at"]
        )
        for r in state.sql(
            "SELECT id, status, class_path, params_json, created_at FROM strategies"
            f" WHERE id IN ({marks})",
            wanted,
        )
    }


def newest_versions(state: SqliteState, strategy_ids: Iterable[str]) -> dict[str, tuple[str, str]]:
    """``{strategy id: (newest version's id, when it was linked)}`` for each
    of ``strategy_ids`` with a newer version that is not retired. The versions
    of a version count too, and the one linked last is the newest."""
    wanted = set(strategy_ids)
    links: dict[str, list[Any]] = {}
    for r in state.sql(
        "SELECT v.newer_id, v.older_id, v.linked_at, v.rowid AS n, s.status"
        " FROM strategy_newer_versions v JOIN strategies s ON s.id = v.newer_id"
    ):
        links.setdefault(str(r["older_id"]), []).append(r)
    out: dict[str, tuple[str, str]] = {}
    for strategy_id in wanted & links.keys():
        seen, waiting, found = {strategy_id}, [strategy_id], []
        while waiting:
            for r in links.get(waiting.pop(), ()):
                newer = str(r["newer_id"])
                if newer in seen:
                    continue
                seen.add(newer)
                waiting.append(newer)
                if r["status"] != "retired":
                    found.append((str(r["linked_at"]), int(r["n"]), newer))
        if found:
            linked_at, _, newest = max(found)
            out[strategy_id] = (newest, linked_at)
    return out


# ---- a follow ----------------------------------------------------------------------


def newer_version_of(state: SqliteState, sub: Subscription) -> NewerVersion | None:
    """What the owner of ``sub`` reads about a newer version, or ``None``. A
    follow that is off says nothing, unless its strategy was retired: then the
    trading run ended it, and the newer version is what its owner looks for."""
    found = newest_versions(state, [sub.strategy_id]).get(sub.strategy_id)
    if found is None:
        return None
    newest, linked_at = found
    rows = _strategies(state, [sub.strategy_id, newest])
    old, new = rows[sub.strategy_id], rows[newest]
    twin = _follow_there(state, sub, newest)
    if not sub.enabled and (old.status != "retired" or twin is not None):
        return None
    changes = _changes(old, new)
    return NewerVersion(
        strategy_id=newest,
        strategy_name=strategy_names(state, [newest])[newest],
        strategy_status=new.status,
        linked_at=linked_at,
        changes=None if changes is None else changes[:MAX_CHANGES],
        n_changes=len(changes or ()),
        move=_move_kind(state, sub, twin),
    )


def _changes(old: _Row, new: _Row) -> list[ChangeInWords] | None:
    try:
        found = what_changed(old.class_path, old.params, new.class_path, new.params)
    except Exception as exc:  # rules that cannot be read never hide the follow
        _log.warning(
            "newer_versions.changes_failed",
            older=old.id,
            newer=new.id,
            error=type(exc).__name__,
        )
        return None
    return [ChangeInWords(kind=c.kind, text=Text.of(c.text)) for c in found]


def _follow_there(state: SqliteState, sub: Subscription, strategy_id: str) -> Subscription | None:
    """The owner's follow of ``strategy_id`` in the same place as ``sub``."""
    rows = state.sql(
        "SELECT * FROM subscriptions WHERE user_id = ? AND strategy_id = ? AND portfolio_id IS ?",
        [sub.user_id, strategy_id, sub.portfolio_id],
    )
    return Subscription.from_row(rows[0]) if rows else None


def _move_kind(state: SqliteState, sub: Subscription, twin: Subscription | None) -> MoveKind:
    stays = sub.mode.trades_live or sub.id in stopped_follows(state, sub.portfolio_id)
    if twin is not None and twin.mode.trades_live:
        # its own control turns a real follow on or off, with its checklist
        return "finish" if twin.enabled and not twin.auto_paused and not stays else "none"
    if twin is not None and twin.enabled and twin.mode is _mode_after(sub):
        return "none" if stays else "finish"
    if twin is not None and twin.enabled and sub.mode is Mode.NOTIFY:
        return "finish"  # the newer one already does more than send alerts
    return "beside" if stays else "switch"


def _mode_after(sub: Subscription) -> Mode:
    return Mode.NOTIFY if sub.mode is Mode.NOTIFY else Mode.PAPER


def move_follow(
    state: SqliteState,
    repo: SubscriptionRepository,
    principal: Principal,
    subscription_id: str,
    to: str,
) -> FollowMove:
    """Move the caller's follow to ``to``, all or nothing. The state is read
    again under the write lock, so a double click moves once."""
    scope = principal.scope
    with state.transaction():
        sub = repo.get(scope, subscription_id)
        found = newest_versions(state, [sub.strategy_id]).get(sub.strategy_id)
        if found is None:
            raise ConflictError("this strategy has no newer version to move to")
        if found[0] != to:
            raise ConflictError(
                "there is a newer version than the one you were shown. Read what changed and "
                "move again"
            )
        twin = _follow_there(state, sub, to)
        kind = _move_kind(state, sub, twin)
        if kind == "none":
            raise ConflictError(
                "you already follow the newer version here. Change that follow instead"
            )
        if kind != "finish":
            mode = _mode_after(sub)
            if twin is None:
                twin = repo.subscribe(
                    scope,
                    strategy_id=to,
                    mode=mode,
                    portfolio_id=sub.portfolio_id,
                    weight=sub.weight,
                    risk_overrides=sub.risk_overrides,
                )
            else:
                repo.set_mode(scope, twin.id, mode, reason=f"moved from {sub.strategy_id}")
                repo.enable(scope, twin.id, reason=f"moved from {sub.strategy_id}")
        assert twin is not None
        if kind != "beside":
            repo.disable(scope, sub.id, reason=f"moved to its newer version {to}")
    _log.info("newer_versions.moved", subscription_id=sub.id, to=to, kind=kind)
    return FollowMove(now=twin.id, left=sub.id)


# ---- the author --------------------------------------------------------------------


class NewerVersions:
    """What a strategy's page shows and its author changes."""

    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def line(self, principal: Principal | None, strategy_id: str) -> StrategyVersions:
        with self._ctx.state() as state:
            return self._line(state, principal, strategy_id)

    def link(self, principal: Principal, strategy_id: str, older_id: str) -> StrategyVersions:
        """Say that ``strategy_id`` is a newer version of ``older_id``, in
        place of any link it had, and tell the followers of the older one."""
        with self._ctx.state() as state:
            with state.transaction():
                rows = _strategies(state, [strategy_id, older_id])
                for wanted in (strategy_id, older_id):
                    if wanted not in rows:
                        raise NotFoundError(f"no strategy with id {wanted!r}")
                require_manager(state, principal, strategy_id)
                if rows[strategy_id].status == "retired":
                    raise ConflictError(
                        "a retired strategy cannot be a newer version. Put it on trial first"
                    )
                if older_id not in {c.id for c in self._candidates(state, rows[strategy_id])}:
                    raise ConflictError(
                        "the older version must be a strategy of the same author that was put on "
                        "trial before this one"
                    )
                before = self._older(state, strategy_id)
                if before != older_id:
                    state.execute(
                        "INSERT INTO strategy_newer_versions (newer_id, older_id, linked_at)"
                        " VALUES (?, ?, ?) ON CONFLICT(newer_id) DO UPDATE SET"
                        " older_id = excluded.older_id, linked_at = excluded.linked_at",
                        [strategy_id, older_id, iso_now()],
                    )
                    AuditLog(state).record(
                        principal.scope.actor,
                        "strategy.newer_version",
                        "strategy",
                        strategy_id,
                        details={"older": older_id} | ({"instead_of": before} if before else {}),
                    )
            if before != older_id:
                _tell_followers(state, older_id, strategy_id)
            return self._line(state, principal, strategy_id)

    def unlink(self, principal: Principal, strategy_id: str) -> StrategyVersions:
        """Take the link back. Follows that moved stay where they are."""
        with self._ctx.state() as state:
            with state.transaction():
                if strategy_id not in _strategies(state, [strategy_id]):
                    raise NotFoundError(f"no strategy with id {strategy_id!r}")
                require_manager(state, principal, strategy_id)
                before = self._older(state, strategy_id)
                if before is not None:
                    state.execute(
                        "DELETE FROM strategy_newer_versions WHERE newer_id = ?", [strategy_id]
                    )
                    AuditLog(state).record(
                        principal.scope.actor,
                        "strategy.newer_version_undone",
                        "strategy",
                        strategy_id,
                        details={"older": before},
                    )
            return self._line(state, principal, strategy_id)

    # ---- internals -------------------------------------------------------------

    @staticmethod
    def _older(state: SqliteState, strategy_id: str) -> str | None:
        rows = state.sql(
            "SELECT older_id FROM strategy_newer_versions WHERE newer_id = ?", [strategy_id]
        )
        return str(rows[0]["older_id"]) if rows else None

    def _line(
        self, state: SqliteState, principal: Principal | None, strategy_id: str
    ) -> StrategyVersions:
        me = _strategies(state, [strategy_id]).get(strategy_id)
        if me is None:
            raise NotFoundError(f"no strategy with id {strategy_id!r}")
        older = self._older(state, strategy_id)
        newest = newest_versions(state, [strategy_id]).get(strategy_id)
        can_link = manages(state, principal, strategy_id) and me.status != "retired"
        candidates = self._candidates(state, me)[:MAX_CANDIDATES] if can_link else []
        named = {older, newest[0] if newest else None, *(c.id for c in candidates)} - {None}
        rows = _strategies(state, [i for i in named if i])
        names = strategy_names(state, rows)

        def ref(wanted: str | None) -> VersionRef | None:
            row = rows.get(wanted or "")
            return row and VersionRef(
                strategy_id=row.id, strategy_name=names[row.id], status=row.status
            )

        return StrategyVersions(
            strategy_id=strategy_id,
            older=ref(older),
            newer=ref(newest[0] if newest else None),
            can_link=can_link,
            candidates=[r for c in candidates if (r := ref(c.id)) is not None],
            suggested=_copied_from(state, strategy_id, [c.id for c in candidates]),
        )

    @staticmethod
    def _candidates(state: SqliteState, me: _Row) -> list[_Row]:
        """Strategies of the same author put on trial before ``me``, the
        newest first. A link always points back in time, so no circle forms."""
        ids = [
            str(r["id"])
            for r in state.sql(
                "SELECT id FROM strategies WHERE id <> ? AND (created_at, rowid) <"
                " (?, (SELECT rowid FROM strategies WHERE id = ?))"
                " ORDER BY created_at DESC, rowid DESC",
                [me.id, me.created_at, me.id],
            )
        ]
        authors = author_ids(state, [me.id, *ids])
        author = authors.get(me.id)
        rows = _strategies(state, [i for i in ids if authors.get(i) == author])
        return [rows[i] for i in ids if i in rows]


def _copied_from(state: SqliteState, strategy_id: str, candidates: list[str]) -> str | None:
    """The newest candidate that shares a Studio lineage with it."""
    if not candidates:
        return None
    marks = ",".join("?" * len(candidates))
    family = {
        str(r["registered_strategy_id"])
        for r in state.sql(
            "SELECT o.registered_strategy_id FROM strategy_drafts d"
            " JOIN strategy_drafts o ON o.lineage_id = d.lineage_id"
            " WHERE d.registered_strategy_id = ? AND d.lineage_id IS NOT NULL"
            f" AND o.registered_strategy_id IN ({marks})",
            [strategy_id, *candidates],
        )
    }
    return next((c for c in candidates if c in family), None)


# ---- the notice --------------------------------------------------------------------


def _tell_followers(
    state: SqliteState,
    older_id: str,
    newer_id: str,
    *,
    publish: Callable[[Any], Any] | None = None,
) -> list[str]:
    """One notice to each person who follows ``older_id``, except its author.
    The same pair is never told twice. A failed send never undoes the link."""
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    names = strategy_names(state, [older_id, newer_id])
    author = author_ids(state, [older_id]).get(older_id)
    told: list[str] = []
    for row in state.sql(
        "SELECT DISTINCT user_id FROM subscriptions WHERE strategy_id = ? AND enabled = 1"
        " ORDER BY user_id",
        [older_id],
    ):
        user_id = str(row["user_id"])
        if user_id == author:
            continue
        event = Event(
            category="order",
            level="info",
            title=f"{names[older_id]} has a newer version",
            body=(
                f"{names[newer_id]} is on trial as its newer version. Your follow did not change. "
                "Open the strategy to read what changed and to move if you want to."
            ),
            audience=Audience.users(user_id),
            dedupe_key=f"newer_version:{older_id}:{newer_id}",
            deep_link=f"/strategies/{older_id}#follow-title",
            strategy_id=older_id,
        )
        try:
            (publish or configured_router(state).publish)(event)
        except Exception as exc:  # the link stands, the notice is best effort
            _log.error("newer_versions.notice_failed", older=older_id, error=type(exc).__name__)
            continue
        told.append(user_id)
    return told
