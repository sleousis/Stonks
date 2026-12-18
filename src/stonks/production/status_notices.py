"""Tell a strategy's followers when its status changes (REQ-STRAT-XA-3,
REQ-ACCT-SUB-14).

Every person with an enabled follow of the strategy, in any mode (notify,
paper, approve, auto), gets one notice on their alert channels with the new
status and the reason. A strategy that left ``active`` has its approve and
auto follows paused in the same transaction
(:func:`stonks.production.auto_pause.pause_auto_for_strategy`). The owner of
a paused follow gets that news in the same one notice, as a ``risk`` alert,
not as a second message.

The registry's ``set_status`` calls :func:`tell_followers` after each change.
A failed send is logged and never undoes the change.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from stonks.logging import get_logger
from stonks.store.state import SqliteState

__all__ = ["STATUS_WORDS", "dedupe_key", "tell_followers"]

_log = get_logger("stonks.production.status_notices")

#: How a notice names each status, in the words the console uses.
STATUS_WORDS: dict[str, str] = {
    "active": "approved",
    "shadow": "on trial",
    "retired": "stopped",
}

Publish = Callable[[Any], Any]


def dedupe_key(strategy_id: str, change_id: int) -> str:
    return f"strategy_status:{strategy_id}:{change_id}"


def _word(status: str | None) -> str:
    return STATUS_WORDS.get(status or "", status or "unknown")


def tell_followers(
    state: SqliteState,
    *,
    change_id: int,
    strategy_id: str,
    from_status: str | None,
    to_status: str,
    reason: str,
    paused: Sequence[str] = (),
    publish: Publish | None = None,
) -> list[str]:
    """Send one notice to each person who follows ``strategy_id``. Returns
    the user ids it went to. ``paused`` are the follow ids this change
    paused. Never raises."""
    try:
        rows = state.sql(
            "SELECT id, user_id, portfolio_id FROM subscriptions"
            " WHERE strategy_id = ? AND enabled = 1 ORDER BY user_id, created_at, id",
            [strategy_id],
        )
    except Exception as exc:  # a schema without subscriptions: nobody to tell
        _log.warning("status_notice.no_followers", strategy_id=strategy_id, error=str(exc))
        return []
    paused_ids = set(paused)
    name = _name(state, strategy_id)
    follows: dict[str, list[Any]] = {}
    for row in rows:
        follows.setdefault(row["user_id"], []).append(row)
    told: list[str] = []
    for user_id, own in follows.items():
        stopped = [r for r in own if r["id"] in paused_ids]
        event = _event(
            user_id, strategy_id, name, from_status, to_status, reason, change_id, stopped
        )
        try:
            if publish is None:
                from stonks.notify.router import configured_router

                configured_router(state).publish(event)
            else:
                publish(event)
        except Exception as exc:  # the change stands, the notice is best effort
            _log.error(
                "status_notice.failed", strategy_id=strategy_id, user_id=user_id, error=str(exc)
            )
            continue
        told.append(user_id)
    return told


def _name(state: SqliteState, strategy_id: str) -> str:
    """The plain name people read (UX-27), the id in words at worst."""
    from stonks.app.strategy_names import strategy_display_name, strategy_names

    try:
        return strategy_names(state, [strategy_id])[strategy_id]
    except Exception:  # a name lookup never stops the notice
        return strategy_display_name(strategy_id)


def _event(
    user_id: str,
    strategy_id: str,
    name: str,
    from_status: str | None,
    to_status: str,
    reason: str,
    change_id: int,
    stopped: list[Any],
) -> Any:
    from stonks.notify.events import Audience, Event

    title = f"{name} is now {_word(to_status)}"
    # The reason goes last: a long one is cut, never the rest.
    moved = f"It moved from {_word(from_status)} to {_word(to_status)}. Why: {reason.strip()}"
    books = {r["portfolio_id"] for r in stopped if r["portfolio_id"]}
    if stopped:
        body = (
            "Your approve and auto follows of it are paused, so nothing is placed for them. "
            f"Check your holdings at the broker. {moved}"
        )
        return Event(
            category="risk",
            level="error",
            title=f"{title}: auto trading paused",
            body=body,
            audience=Audience.users(user_id),
            dedupe_key=dedupe_key(strategy_id, change_id),
            deep_link="/",  # My strategies on Today, where a follow resumes
            strategy_id=strategy_id,
            portfolio_id=next(iter(books)) if len(books) == 1 else None,
        )
    leaving = from_status == "active" or to_status == "retired"
    return Event(
        category="order",
        level="warning" if leaving else "info",
        title=title,
        body=moved,
        audience=Audience.users(user_id),
        dedupe_key=dedupe_key(strategy_id, change_id),
        deep_link="/",
        strategy_id=strategy_id,
    )
