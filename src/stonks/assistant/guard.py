"""The assistant's safety envelope around a person (roadmap 20.4).

Deterministic checks that decide what the assistant may do, whatever the
model says:

- **Frozen.** A burst of writes (more than ``max_writes_per_minute`` or
  ``max_writes_per_hour``) freezes the person's assistant for
  ``freeze_minutes``: it runs research only and writes nothing. The person
  may clear it in the web app (a fresh second factor).
- **Kill switch.** While a kill switch covers the person (global or theirs),
  the assistant is research only too.
- **Writes are counted** from ``audit_log``: every write the assistant ran
  or proposed writes an ``assistant.write`` row there beside its
  ``assistant_pending_actions`` row. The audit row outlives the
  conversation, so deleting one does not reset the limit. The check and the
  rows are one write transaction (:meth:`ConversationStore.reserve_action`),
  so two turns at once cannot both pass the limit.

Any error while checking counts as frozen: fail closed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from stonks.accounts.audit import AuditLog
from stonks.accounts.timezones import user_zone_name
from stonks.assistant.settings import AssistantEnvelope
from stonks.assistant.store import WRITE_AUDIT_ACTION
from stonks.core.zones import moment_text
from stonks.logging import get_logger
from stonks.production.halts import active_halts
from stonks.store.state import SqliteState

_log = get_logger("stonks.assistant.guard")

#: The audit row each freeze writes, and who writes it.
FREEZE_AUDIT_ACTION = "assistant.freeze"
FREEZE_ACTOR = "system:assistant"


@dataclass(frozen=True)
class Gate:
    """What the assistant may do for one person right now."""

    #: No write tool at all (frozen, kill switch, research-only setting).
    research_only: bool
    #: Order drafts may be offered (the envelope allows them and not frozen).
    order_tools: bool
    frozen_until: str | None = None
    reason: str | None = None


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def frozen_until(state: SqliteState, user_id: str, now: datetime) -> tuple[str, str] | None:
    """``(until, reason)`` while the person's assistant is frozen."""
    rows = state.sql(
        "SELECT frozen_until, reason FROM assistant_freezes WHERE user_id = ? AND frozen_until > ?",
        [user_id, _iso(now)],
    )
    return (rows[0]["frozen_until"], rows[0]["reason"]) if rows else None


def freeze(state: SqliteState, user_id: str, minutes: float, reason: str, now: datetime) -> str:
    until = _iso(now + timedelta(minutes=minutes))
    state.execute(
        "INSERT INTO assistant_freezes (user_id, frozen_until, reason, created_at)"
        " VALUES (?, ?, ?, ?) ON CONFLICT (user_id) DO UPDATE SET"
        " frozen_until = excluded.frozen_until, reason = excluded.reason,"
        " created_at = excluded.created_at",
        [user_id, until, reason, _iso(now)],
    )
    # the freeze row is overwritten by the next one: the audit row keeps the
    # count for the admin usage page (CHAT-PRIV-10)
    AuditLog(state).record(
        FREEZE_ACTOR,
        FREEZE_AUDIT_ACTION,
        "user",
        user_id,
        details={"until": until, "reason": reason},
        at=now,
    )
    _log.warning("assistant.frozen", user_id=user_id, until=until, reason=reason)
    return until


def clear_freeze(state: SqliteState, user_id: str, *, actor: str, reason: str) -> bool:
    """Let the assistant write again, with an audit row naming who and why."""
    with state.transaction():
        cur = state.execute("DELETE FROM assistant_freezes WHERE user_id = ?", [user_id])
        if cur.rowcount:
            AuditLog(state).record(
                actor, "assistant.unfreeze", "user", user_id, details={"reason": reason}
            )
    return bool(cur.rowcount)


def writes_since(state: SqliteState, user_id: str, since: datetime) -> int:
    rows = state.sql(
        "SELECT COUNT(*) AS n FROM audit_log WHERE actor = ? AND action = ? AND created_at >= ?",
        [f"user:{user_id}", WRITE_AUDIT_ACTION, _iso(since)],
    )
    return int(rows[0]["n"])


def over_rate(
    state: SqliteState, user_id: str, envelope: AssistantEnvelope, now: datetime
) -> str | None:
    """Why one more write would be a burst, or ``None``."""
    minute = writes_since(state, user_id, now - timedelta(minutes=1))
    if minute >= envelope.max_writes_per_minute:
        return f"more than {envelope.max_writes_per_minute} writes in a minute"
    hour = writes_since(state, user_id, now - timedelta(hours=1))
    if hour >= envelope.max_writes_per_hour:
        return f"more than {envelope.max_writes_per_hour} writes in an hour"
    return None


def write_limiter(
    user_id: str, envelope: AssistantEnvelope, *, clock: Callable[[], datetime]
) -> Callable[[SqliteState], str | None]:
    """The loop's write check for one person: refuse (and freeze) on a
    burst. It runs inside the store's write transaction, so the count and
    the new action row are atomic. Fails closed."""

    def check(state: SqliteState) -> str | None:
        now = clock()
        try:
            burst = over_rate(state, user_id, envelope, now)
            if burst is None:
                return None
            until = freeze(state, user_id, envelope.freeze_minutes, burst, now)
        except Exception as exc:
            _log.error("assistant.write_check_failed", error=str(exc))
            return "Not run: the safety check failed, so nothing was changed."
        at = moment_text(datetime.fromisoformat(until), user_zone_name(state, user_id))
        return (
            f"Not run: {burst}. The assistant is frozen until {at}. The person can "
            "unfreeze it in the web app."
        )

    return check


def kill_in_force(state: SqliteState, user_id: str, now: datetime) -> bool:
    """A kill switch covers the person: global, or on all their books."""
    return any(
        h.kind == "kill" and h.scope in ("global", "user")
        for h in active_halts(state, now.date(), user_id=user_id)
    )


#: The chat modes, in the order Shift+Tab cycles them.
MODES: tuple[str, ...] = ("ask", "auto", "research")
RESEARCH_REASON = "Research only"


def modes_allowed(*, role: str, gate: Gate) -> tuple[str, ...]:
    """The chat modes a person may pick now. A viewer, or a frozen or
    halted desk, stays at research: role and halt limits always win."""
    if role in ("viewer", "deputy") or gate.research_only:
        return ("research",)
    return MODES


def gate_for(
    state: SqliteState,
    user_id: str,
    envelope: AssistantEnvelope,
    *,
    research_only: bool = False,
    mode: str | None = None,
    now: datetime | None = None,
) -> Gate:
    """The gate for one turn. Fails closed: an error means research only.
    A chat in ``research`` mode is research only: write tools are refused
    and no order is suggested."""
    now = now or datetime.now(UTC)
    try:
        frozen = frozen_until(state, user_id, now)
        if frozen is not None:
            return Gate(True, False, frozen[0], f"frozen: {frozen[1]}")
        if kill_in_force(state, user_id, now):
            return Gate(True, False, None, "Stop trading is on")
    except Exception as exc:
        _log.error("assistant.gate_failed", user_id=user_id, error=str(exc))
        return Gate(True, False, None, "the safety check failed")
    if research_only:
        return Gate(True, False, None, "research only")
    if mode == "research":
        return Gate(True, False, None, RESEARCH_REASON)
    return Gate(False, envelope.order_tools, None, None)
