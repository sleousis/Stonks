"""A tick that trades a stale stored universe says so (REQ-UNIV-SET-26).

When ``[production].universe`` names a stored universe whose last refresh is
older than two session closes, or whose last refresh did not finish, the
tick still trades its members (the last good refresh), logs a warning, adds
``stale_universe`` to its summary and tells the admins once per universe and
day. A dry run logs and reports but sends nothing. Warn only: the tick never
stops over it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime, time
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.production.hooks import PostTickHook, TickHookContext, register_hook

_log = get_logger("stonks.production.hooks.stale_universe")


def _calendar() -> Any:
    try:
        from stonks.scheduling.calendar import US_CALENDAR, get_calendar

        return get_calendar(US_CALENDAR)
    except Exception:  # weekdays stand in
        return None


def stale_universe_event(universe_id: str, name: str | None, reason: str, as_of: str) -> Any:
    from stonks.notify.events import Audience, Event

    label = name or universe_id
    return Event(
        category="system",
        level="warning",
        title=f"The trading universe {label} is out of date",
        body=(
            f"{reason} Today's run traded the members of its last good refresh. "
            "Refresh it on the Universes page."
        ),
        audience=Audience.admins(),
        dedupe_key=f"universe_stale:{universe_id}:{as_of}",
        deep_link=f"/universes/{universe_id}",
    )


@register_hook
class StaleUniverseHook(PostTickHook):
    name = "stale_universe"
    stage = "tick"
    order = 40

    #: Replaced in tests; ``None`` publishes through the configured router.
    publish: Callable[[Any], Any] | None = None

    def run(self, ctx: TickHookContext) -> Mapping[str, Any] | None:
        universe_id = getattr(ctx.settings, "universe_id", None)
        if not universe_id:
            return None
        from stonks.universes import UniverseStore
        from stonks.universes.staleness import as_utc, universe_staleness

        store = UniverseStore(ctx.lake)
        if not store.exists(universe_id):
            return None
        definition = store.get(universe_id)
        failure = store.refresh_failures().get(universe_id)
        # A replay of an old day judges the refresh as it stood that evening.
        day_end = datetime.combine(ctx.as_of, time(23, 59, 59), tzinfo=UTC)
        now = min(SYSTEM_CLOCK.now(), day_end)
        if failure is not None and as_utc(failure[0]) > now:
            failure = None
        staleness = universe_staleness(
            definition.refreshed_at, failure[0] if failure else None, now, _calendar
        )
        if not staleness.stale or staleness.reason is None:
            return None
        refreshed = definition.refreshed_at.isoformat() if definition.refreshed_at else None
        _log.warning(
            "tick.universe_stale",
            tick_id=ctx.tick_id,
            universe_id=universe_id,
            refreshed_at=refreshed,
            reason=staleness.reason,
        )
        notified = False
        if not ctx.dry_run:
            event = stale_universe_event(
                universe_id, definition.name, staleness.reason, ctx.as_of.isoformat()
            )
            try:
                if self.publish is not None:
                    self.publish(event)
                else:
                    from stonks.notify.router import configured_router

                    configured_router(ctx.state).publish(event)
                notified = True
            except Exception as exc:  # a failed send never fails the tick
                _log.warning("tick.universe_stale_notify_failed", error=str(exc)[:200])
        return {
            "stale_universe": {
                "universe_id": universe_id,
                "refreshed_at": refreshed,
                "reason": staleness.reason,
                "notified": notified,
            }
        }
