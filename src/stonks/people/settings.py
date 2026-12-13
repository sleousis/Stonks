"""``[accounts.people]``: how far back the people portal looks."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class PeopleSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Failed jobs, deliveries and sign-in tries of this many days count.
    window_days: int = Field(default=7, ge=1, le=90)
    #: Rows in each list of a person's page.
    rows: int = Field(default=10, ge=1, le=100)
    #: A broker that still accepts the sign-in needs attention after this
    #: many failed syncs in a row (one failure often fixes itself).
    sync_failures: int = Field(default=3, ge=1)
