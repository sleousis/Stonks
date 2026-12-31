"""``[calendars]`` settings: who says whether a report date is confirmed
(REQ-UNIV-CAL-5)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["CalendarsSettings"]


class CalendarsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The source asked, after each refresh, whether the next report dates of
    #: the tickers people follow are confirmed or estimated. Empty: nobody is
    #: asked, and a date says nothing when its own source does not.
    date_status_source: str = "yahoo"
    #: Tickers asked per refresh, soonest report first. It is one request
    #: each, and the lake waits for them.
    date_status_tickers: int = Field(default=60, ge=0, le=1_000)
    #: Failures in a row after which the rest wait for the next refresh.
    date_status_failures: int = Field(default=3, ge=1, le=100)
