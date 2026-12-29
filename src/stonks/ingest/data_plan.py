"""The data plan's end date and licence (REQ-DATA-LOSS-5, REQ-DATA-GOV-4).

- :func:`plan_reminders` and :func:`send_plan_reminders`: an admin records
  the day each source's plan ends (``[ensure] plan_ends``, a console
  setting). The ``data_plan_reminders`` job tells every admin 30, 7 and 1
  days before, once per mark (the notification's dedupe key). A day missed
  while the PC was off still sends the mark it is in.
- :func:`licence_warning`: the sources the Settings page warns an admin about.
  A personal plan (``[sources.<id>] licence``, REQ-DATA-SRC-11) covers one
  person (LEAD25), so it warns while more than one person has an active
  account (:func:`active_people`), or while sign-up is not closed and the
  install is reachable from the internet (:func:`reachable_from_internet`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from stonks.core.progress import counted
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.ingest.data_plan")

#: Days before the end a reminder goes out, largest first.
MARKS: tuple[int, ...] = (30, 7, 1)
#: How far back a session from the internet still says the install is
#: reachable from outside the tailnet.
REACH_WINDOW_DAYS = 30
#: Source ids in words.
SOURCE_NAMES: dict[str, str] = {"eodhd": "EODHD", "yahoo": "Yahoo"}


@dataclass(frozen=True)
class PlanReminder:
    source: str
    ends: date
    days_left: int
    #: The mark this day falls under (30, 7 or 1).
    mark: int

    @property
    def dedupe_key(self) -> str:
        return f"data_plan_end:{self.source}:{self.ends.isoformat()}:{self.mark}"


def _name(source: str) -> str:
    return SOURCE_NAMES.get(source, source)


def plan_reminders(plan_ends: Mapping[str, date | None], today: date) -> list[PlanReminder]:
    """The reminder due ``today`` per source with a recorded end date: the
    smallest mark at or above the days left. Nothing after the end."""
    out: list[PlanReminder] = []
    for source, ends in sorted(plan_ends.items()):
        if ends is None:
            continue
        left = (ends - today).days
        if left < 0 or left > MARKS[0]:
            continue
        mark = min(m for m in MARKS if m >= max(left, 1))
        out.append(PlanReminder(source=source, ends=ends, days_left=left, mark=mark))
    return out


def send_plan_reminders(
    state: SqliteState,
    plan_ends: Mapping[str, date | None],
    today: date,
    publish: Callable[[Any], Any] | None = None,
) -> int:
    """Send today's reminders to every admin. Returns how many went to the
    router (it drops a key it already sent). Never raises on a failed send."""
    from stonks.notify.events import Audience, Event

    if publish is None:
        from stonks.notify.router import configured_router

        publish = configured_router(state).publish
    sent = 0
    for r in plan_reminders(plan_ends, today):
        name = _name(r.source)
        when = "tomorrow" if r.days_left == 1 else "today" if r.days_left == 0 else None
        title = (
            f"Your {name} data plan ends {when}"
            if when
            else f"Your {name} data plan ends in {r.days_left} days"
        )
        event = Event(
            category="system",
            level="warning" if r.mark > 1 else "error",
            title=title,
            body=(
                f"The {name} plan ends on {r.ends.isoformat()} ({counted(r.days_left, 'day')} left) "
                "and its data stops updating then. Renew it, or plan which data Stonks keeps. After "
                "a personal plan ends, only its holder may use the stored data, privately."
            ),
            audience=Audience.admins(),
            dedupe_key=r.dedupe_key,
            deep_link="/ops/settings",
        )
        try:
            publish(event)
        except Exception as exc:
            _log.error("data_plan.remind_failed", source=r.source, error=str(exc))
            continue
        sent += 1
    return sent


def reachable_from_internet(
    state: SqliteState, now: datetime, *, request_ip: str | None = None
) -> bool:
    """Whether the install answered someone outside the tailnet and the home
    network: this request, or a session started in the last
    :data:`REACH_WINDOW_DAYS` days from a public address."""
    from stonks.auth.notices import describe_place

    if request_ip and describe_place(request_ip) == "Internet":
        return True
    since = (now - timedelta(days=REACH_WINDOW_DAYS)).astimezone(UTC).isoformat(timespec="seconds")
    try:
        rows = state.sql(
            "SELECT DISTINCT ip FROM sessions WHERE ip IS NOT NULL AND created_at >= ?", [since]
        )
    except Exception as exc:  # an old state without sessions
        _log.warning("data_plan.sessions_unreadable", error=str(exc))
        return False
    return any(describe_place(r["ip"]) == "Internet" for r in rows)


def plan_licences(settings: Any) -> dict[str, str | None]:
    """The licence class of every source with a data plan (``[ensure.plans]``),
    as ``[sources.<id>] licence`` records it: the one place a licence is kept."""
    return {
        source: getattr(getattr(settings.sources, source, None), "licence", None)
        for source in settings.ensure.plans
    }


def active_people(state: SqliteState) -> int:
    """How many people have an active account."""
    rows = state.sql("SELECT COUNT(*) AS n FROM users WHERE status = 'active'")
    return int(rows[0]["n"])


def licence_warning(
    signup_mode: str | None,
    licences: Mapping[str, str | None],
    *,
    reachable: bool,
    people: int = 1,
) -> list[str]:
    """The sources (in words) the Settings page warns about, or ``[]``: the
    source is recorded as a personal licence, and more than one person has an
    account or a stranger could make one (sign-up is not closed and the
    install is reachable from the internet). Unset sign-up is not closed.
    The console says the sentence, so it can be translated."""
    if people <= 1 and (signup_mode == "closed" or not reachable):
        return []
    return sorted(_name(s) for s, kind in licences.items() if kind == "personal")
