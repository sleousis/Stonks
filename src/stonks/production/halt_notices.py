"""What people are told when a halt ends (REQ-NOTIF-TRADE-9,
REQ-PORT-HALT-28).

- :func:`notify_cleared`: a person resumed or cleared a halt. The people the
  trip told hear who did it and why, with the PAPER or LIVE stamp.
- :func:`notify_self_closed`: the operational halt closed because the health
  checks pass again. The admins the trip told hear it, and so does every
  owner of a portfolio it covered: their buying resumed, and why it had
  stopped.

Both send once per halt (one dedupe key), and neither raises: the halt is
already over. A notice never says trading resumed while another halt still
holds the same orders.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.production.halts import (
    Halt,
    Publish,
    active_halts,
    covered_portfolios,
    covers_words,
    sentence,
    trip_audience,
)
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.notify.events import Event

__all__ = ["cleared_key", "notify_cleared", "notify_self_closed"]

_log = get_logger("stonks.production.halt_notices")

#: Why the operational halt had opened, for a trader, by health check name.
_CAUSES = {
    "freshness": "prices were out of date",
    "stuck_ticks": "a trading run was stuck",
    "stuck_ingest_runs": "a data update was stuck",
    "price_check": "prices did not agree with a second source",
    "lake_open": "the market data file could not be read",
    "restored from backup": "a backup was brought back",
}


def cleared_key(halt: Halt) -> str:
    """One notice per person and halt."""
    return f"halt-cleared:{halt.id}"


def notify_cleared(state: SqliteState, halt: Halt, publish: Publish | None = None) -> None:
    """Tell the trip's audience that a person ended ``halt``."""
    try:
        _send(state, halt, _cleared_events(state, halt), publish)
    except Exception as exc:
        _log.error("halt.clear_notify_failed", halt_id=halt.id, error=str(exc))


def notify_self_closed(state: SqliteState, halt: Halt, publish: Publish | None = None) -> None:
    """Tell the owners the operational ``halt`` covered, then the trip's
    audience, that the checks pass again and it closed by itself."""
    try:
        events = [*_owner_events(state, halt), *_cleared_events(state, halt)]
        _send(state, halt, events, publish)
    except Exception as exc:
        _log.error("halt.clear_notify_failed", halt_id=halt.id, error=str(exc))


def _send(state: SqliteState, halt: Halt, events: list[Event], publish: Publish | None) -> None:
    from stonks.notify.router import configured_router

    send = publish or configured_router(state).publish
    for event in events:
        try:
            send(event)
        except Exception as exc:
            _log.error("halt.clear_notify_failed", halt_id=halt.id, error=str(exc))


def _cleared_events(state: SqliteState, halt: Halt) -> list[Event]:
    from stonks.notify.events import Audience, Event

    still = _still_held(state, halt)
    kind = halt.kind.replace("_", " ")
    if halt.kind == "kill":
        title = "Trading resumed" if not still else "Stop trading ended, another halt still holds"
    else:
        title = f"Halt cleared: {kind}"
    what = "new orders" if halt.halt == "all" else "new buys"
    covers = covers_words(state, halt)
    first = (
        f"Another halt still blocks {_mode_words(still)} for {covers}."
        if still
        else f"{what.capitalize()} can go out again for {covers}."
    )
    audience = trip_audience(halt)
    live = _real_money(state, covered_portfolios(state, halt))
    events = [
        Event(
            category="risk",
            level="info",
            title=title,
            body=f"{first} Ended by {_who(state, halt)}. {sentence(halt.clear_reason or '')}",
            audience=audience,
            dedupe_key=cleared_key(halt),
            deep_link=f"/ops/halts?halt={halt.id}",
            portfolio_id=halt.portfolio_id,
            live=live,
        )
    ]
    if halt.kind == "runaway" and audience.kind != "admins":
        # The admins heard of the trip without whose book it is or why.
        events.append(
            Event(
                category="risk",
                level="info",
                title=f"Halt cleared: {kind}",
                body="The halt on a portfolio whose run tried to send too many orders has ended.",
                audience=Audience.admins(),
                dedupe_key=cleared_key(halt),
                deep_link=f"/ops/halts?halt={halt.id}",
                live=live,
            )
        )
    return events


def _owner_events(state: SqliteState, halt: Halt) -> list[Event]:
    """One event per owner of a portfolio the halt covered, stamped PAPER or
    LIVE by that person's own portfolios."""
    from stonks.notify.events import Audience, Event

    owners: dict[str, list[str]] = {}
    covered = set(covered_portfolios(state, halt))
    for row in state.sql("SELECT id, owner_id FROM portfolios ORDER BY id"):
        if row["id"] in covered and row["owner_id"]:
            owners.setdefault(str(row["owner_id"]), []).append(str(row["id"]))
    on = _today()
    out: list[Event] = []
    for owner, portfolios in sorted(owners.items()):
        held = [bool(active_halts(state, on, portfolio_id=p, user_id=owner)) for p in portfolios]
        if all(held):
            title = "Price and run checks pass again"
            tail = "Another halt still holds your orders."
        else:
            title = "Buying resumed"
            tail = "New buys can go out again."
            if any(held):
                tail += " Another halt still holds orders on some of your portfolios."
        out.append(
            Event(
                category="risk",
                level="info",
                title=title,
                body=f"Stonks had paused new buys because {_cause(halt)}. The checks pass again. {tail}",
                audience=Audience.users(owner),
                dedupe_key=cleared_key(halt),
                deep_link=f"/ops/halts?halt={halt.id}",
                live=_real_money(state, portfolios),
            )
        )
    return out


def _cause(halt: Halt) -> str:
    found = [words for name, words in _CAUSES.items() if name in halt.reason]
    return " and ".join(found) if found else "a health check failed"


def _still_held(state: SqliteState, halt: Halt) -> list[Halt]:
    """Other halts in force over everything ``halt`` covered."""
    owner = halt.user_id
    if halt.scope == "portfolio":
        rows = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [halt.portfolio_id])
        owner = rows[0]["owner_id"] if rows else None
    found = active_halts(state, _today(), portfolio_id=halt.portfolio_id, user_id=owner)
    return [h for h in found if h.id != halt.id]


def _mode_words(halts: list[Halt]) -> str:
    return "new orders" if any(h.halt == "all" for h in halts) else "new buys"


def _who(state: SqliteState, halt: Halt) -> str:
    """Who ended it, in words: "you" when only that person reads it, a
    person's name, the command line, or Stonks itself."""
    actor = halt.cleared_by or ""
    if actor == "service:cli":
        return "the operator on the command line"
    if not actor.startswith("user:"):
        return "Stonks"
    uid = actor.removeprefix("user:")
    if halt.scope == "user" and halt.user_id == uid:
        return "you"
    if halt.scope == "portfolio":
        rows = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [halt.portfolio_id])
        if rows and rows[0]["owner_id"] == uid:
            return "you"
    rows = state.sql("SELECT display_name FROM users WHERE id = ?", [uid])
    name = str(rows[0]["display_name"] or "").strip() if rows else ""
    return name or "another person"


def _real_money(state: SqliteState, portfolios: list[str]) -> bool:
    from stonks.notify.router import portfolio_is_real_money

    return any(portfolio_is_real_money(state, p) for p in portfolios)


def _today() -> date:
    return SYSTEM_CLOCK.now().date()
