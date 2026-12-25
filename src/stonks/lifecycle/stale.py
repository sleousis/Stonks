"""The stale candidate alert (REQ-STRAT-MODEL-18, SR 26-2 ongoing monitoring).

A candidate version waits for someone to swap it in or reject it. One left
for ``[lifecycle] stale_candidate_days`` (default 60) or longer gets one
alert to the admins: the ``stale_candidates`` tick hook runs
:func:`send_stale_candidate_alerts` after every real tick, and the
notification's dedupe key names the strategy and version, so each admin
hears about each candidate once however often the check runs. Nothing
changes on its own: the candidate keeps running as a model book.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import quote

from stonks.logging import get_logger

__all__ = ["StaleCandidate", "send_stale_candidate_alerts", "stale_candidates", "stale_events"]

_log = get_logger("stonks.lifecycle.stale")


@dataclass(frozen=True)
class StaleCandidate:
    strategy_id: str
    version: int
    #: When the candidate was fitted (ISO, UTC).
    created_at: str
    #: Whole days from its fit to the check day.
    age_days: int


def stale_candidates(state: Any, *, as_of: date, days: int) -> list[StaleCandidate]:
    """Candidates of strategies that are not retired, fitted ``days`` or
    more days before ``as_of``, oldest first (none in a database from before
    model versions)."""
    if not state.sql(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'model_versions'"
    ):
        return []
    rows = state.sql(
        "SELECT mv.strategy_id, mv.version, mv.created_at FROM model_versions mv"
        " JOIN strategies s ON s.id = mv.strategy_id"
        " WHERE mv.status = 'candidate' AND s.status <> 'retired'"
        " ORDER BY mv.created_at, mv.strategy_id, mv.version"
    )
    found: list[StaleCandidate] = []
    for row in rows:
        try:
            fitted = date.fromisoformat(str(row["created_at"])[:10])
        except ValueError:
            continue
        age = (as_of - fitted).days
        if age >= days:
            found.append(
                StaleCandidate(row["strategy_id"], int(row["version"]), row["created_at"], age)
            )
    return found


def stale_events(stale: list[StaleCandidate]) -> list[Any]:
    """One admin event per stale candidate."""
    from stonks.notify.events import Audience, Event

    return [
        Event(
            category="system",
            level="warning",
            title=f"Model v{c.version} of {c.strategy_id} is still waiting",
            body=(
                f"This new fit has waited {c.age_days} days for someone to swap it in or "
                "reject it. It keeps running on its test book until then."
            ),
            audience=Audience.admins(),
            dedupe_key=f"stale_candidate:{c.strategy_id}:v{c.version}",
            deep_link=f"/strategies/{quote(c.strategy_id, safe='')}?tab=versions",
            strategy_id=c.strategy_id,
        )
        for c in stale
    ]


def send_stale_candidate_alerts(
    state: Any,
    *,
    as_of: date,
    days: int,
    publish: Callable[[Any], Any] | None = None,
) -> list[StaleCandidate]:
    """Alert the admins about every stale candidate, and return them. A
    failed send is logged and never raises."""
    stale = stale_candidates(state, as_of=as_of, days=days)
    if not stale:
        return []
    if publish is None:
        from stonks.notify.router import configured_router

        publish = configured_router(state).publish
    for event in stale_events(stale):
        try:
            publish(event)
        except Exception as exc:
            _log.error("lifecycle.stale_alert_failed", dedupe_key=event.dedupe_key, error=str(exc))
    return stale
