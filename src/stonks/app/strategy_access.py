"""Who made a strategy, and who may govern it (Owner S10).

Any trader may put a strategy on trial and approve one, because neither
starts or changes anybody else's trading. Demoting, retiring and swapping a
model version can: they pause or redirect the follows of everyone on that
strategy. So those stay with the strategy's author and with admins.

The author is the person who put it on trial. :func:`record_author` writes
that once, as a ``config`` row of the append-only ``status_changes`` log. A
strategy registered before that row existed has the owner of the Studio
draft it came from. The starter set, and anything registered from the
shell, has no author, so only admins govern those.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from stonks.accounts.models import DEFAULT_OWNER_ID, Role
from stonks.app.errors import ConflictError
from stonks.auth.errors import PermissionDenied
from stonks.auth.principal import ApiScope, Principal
from stonks.registry.provenance import is_source
from stonks.registry.store import StrategyRegistry

__all__ = [
    "ANOTHER_MEMBER",
    "REGISTERED_REASON",
    "approver_id",
    "author_ids",
    "hold_live_follows",
    "manages",
    "record_author",
    "record_job_author",
    "refuse_restarting_others",
    "require_manager",
    "visible_creator",
]

#: The reason of the ``config`` row that names a strategy's author.
REGISTERED_REASON = "Put on trial"
#: What ``created_by`` says of another person to somebody who is no admin.
ANOTHER_MEMBER = "member"


def record_author(registry: StrategyRegistry, strategy_id: str, owner_id: str | None) -> None:
    """Record that ``owner_id`` put ``strategy_id`` on trial (nothing for a
    job or draft without an owner). The person also becomes its creator
    when a source (the lab, the Studio) registered it (REQ-STRAT-REG-16)."""
    if owner_id:
        registry.set_creator(strategy_id, owner_id)
        registry.record_intervention(
            "config",
            actor=f"user:{owner_id}",
            reason=REGISTERED_REASON,
            strategy_id=strategy_id,
        )


def record_job_author(
    state: Any, registry: StrategyRegistry, job_id: str, strategy_ids: Iterable[str]
) -> None:
    """Record the owner of the lab job that put these strategies on trial."""
    ids = list(strategy_ids)
    rows = state.sql("SELECT owner_id FROM jobs WHERE id = ?", [job_id]) if ids else []
    owner = rows[0]["owner_id"] if rows else None
    for strategy_id in ids:
        record_author(registry, strategy_id, owner)


def author_ids(state: Any, strategy_ids: Iterable[str]) -> dict[str, str]:
    """The author's user id per strategy that has one."""
    ids = sorted({i for i in strategy_ids if i})
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    out = {
        str(r["sid"]): str(r["owner_id"])
        for r in state.sql(
            "SELECT registered_strategy_id AS sid, owner_id FROM strategy_drafts"
            f" WHERE registered_strategy_id IN ({marks}) AND owner_id IS NOT NULL",
            ids,
        )
    }
    recorded: dict[str, str] = {}
    for r in state.sql(
        "SELECT strategy_id, actor FROM status_changes WHERE kind = 'config' AND reason = ?"
        f" AND actor LIKE 'user:%' AND strategy_id IN ({marks}) ORDER BY id",
        [REGISTERED_REASON, *ids],
    ):
        recorded.setdefault(str(r["strategy_id"]), str(r["actor"]).removeprefix("user:"))
    return out | recorded


def visible_creator(created_by: str | None, principal: Principal | None) -> str | None:
    """``created_by`` as ``principal`` may read it. A person's id is for that
    person and the admins; anybody else reads :data:`ANOTHER_MEMBER`, so the
    strategy list never tells one trader who the others are."""
    if created_by is None or is_source(created_by) or principal is None:
        return created_by
    if principal.role is Role.ADMIN or principal.scope.is_service:
        return created_by
    return created_by if created_by == principal.user_id else ANOTHER_MEMBER


def manages(state: Any, principal: Principal | None, strategy_id: str) -> bool:
    """``principal`` may demote, retire, review or swap ``strategy_id``: its
    author, or an admin whose credential carries the admin scope."""
    if principal is None:
        return False
    if principal.role is Role.ADMIN and principal.has(ApiScope.ADMIN):
        return True
    if not principal.role.can_trade:
        return False
    return author_ids(state, [strategy_id]).get(strategy_id) == principal.user_id


def require_manager(state: Any, principal: Principal, strategy_id: str) -> None:
    if not manages(state, principal, strategy_id):
        raise PermissionDenied(
            "only the person who made this strategy or an admin can do this, because it can "
            "change other people's trading. You can stop your own follow at any time"
        )


def approver_id(actor: str) -> str:
    """The person behind an approval's audit actor. The shell (``cli:...``)
    acts as the server's owner, as it does for ``stonks users``."""
    return actor.removeprefix("user:") if actor.startswith("user:") else DEFAULT_OWNER_ID


def hold_live_follows(state: Any, strategy_id: str, status: str) -> list[str]:
    """Part of an approval, with the ``status`` the strategy left. An
    approve or auto follow of a strategy that is not active may not trade,
    and the next trading run would pause it (BE-01). Pause one that nobody
    paused yet, or this approval would start its real orders. Its owner
    resumes it through the checklist. Returns the paused ids."""
    from stonks.production.auto_pause import pause_auto_for_strategy

    return pause_auto_for_strategy(state, strategy_id, status)


def refuse_restarting_others(state: Any, strategy_id: str, approver: str) -> None:
    """Approving a stopped strategy would start the paper follows that are
    still on it again. When one of them is somebody else's, refuse: an
    approval never starts or changes another person's trading. Approve and
    auto follows stay paused (:func:`hold_live_follows`)."""
    others = state.sql(
        "SELECT 1 FROM subscriptions WHERE strategy_id = ? AND enabled = 1"
        " AND mode = 'paper' AND portfolio_id IS NOT NULL AND user_id <> ? LIMIT 1",
        [strategy_id, approver],
    )
    if others:
        raise ConflictError(
            "this strategy was stopped and other people still follow it, so approving it would "
            "start their trading again. Its author or an admin puts it back on trial first"
        )
