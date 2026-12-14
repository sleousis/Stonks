"""The shape of ``GET /api/status/components``.

Public-safe by construction: a state, a fixed sentence with no figures,
and timestamps. Never an email, a name, an id, a ticker, an amount, a
quota count, a path, a host or error text (a test bans them).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from stonks.app.serialize import UtcDatetime

#: ``off``: not set up here, so not judged. ``unknown``: no reading yet, or
#: the last one is too old to trust.
ComponentState = Literal["up", "degraded", "down", "off", "unknown"]
OverallState = Literal["up", "degraded", "down"]
ComponentGroup = Literal["data", "research", "trading", "notifications", "assistant", "platform"]


class StatusComponentView(BaseModel):
    name: str = Field(description="The component's name for people.")
    group: ComponentGroup
    state: ComponentState
    message: str = Field(description="A plain sentence on what the state means. No figures.")
    #: When the reading served was taken (``None``: none taken yet).
    measured_at: UtcDatetime | None = None
    #: Seconds since ``measured_at`` (``None``: none taken yet).
    age_seconds: float | None = None
    #: A fresh check is still running: the reading served may be old (P49).
    refreshing: bool = False


class StatusComponentsView(BaseModel):
    checked_at: UtcDatetime
    #: ``down`` when any component is down, ``degraded`` when any is
    #: degraded or unknown, else ``up``. ``off`` never counts.
    overall: OverallState
    #: Keyed by a stable component key (``backfill``, ``lake``, ...).
    components: dict[str, StatusComponentView]


class OutageView(BaseModel):
    """One part that is down, in one line for the console."""

    key: str = Field(description="The component's stable key (`scheduler`, `broker`, ...).")
    name: str = Field(description="The component's name for people.")
    message: str = Field(description="A plain sentence on what is wrong. No figures.")
    since: UtcDatetime = Field(description="Since when it is down, as far as Stonks knows.")


class OutagesView(BaseModel):
    """What is down now that a signed-in person should know about."""

    checked_at: UtcDatetime
    outages: list[OutageView]


class StatusPageView(BaseModel):
    """Where the public status page lives (``[status_board] page_url``),
    for the console's link. ``None`` when not set."""

    url: str | None = None
