"""``[screener]`` settings (roadmap 20.11): how big a screen may be, when the
console runs it as a background job, and how long a result is reused."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["ScreenerSettings"]


class ScreenerSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: A screen whose rule keeps more candidates than this fails with a
    #: message that says how to narrow it.
    max_candidates: int = Field(default=10_000, ge=1, le=1_000_000)
    #: Above this many candidates the console runs the screen as a
    #: background job with progress. Direct runs still work up to the cap.
    job_threshold: int = Field(default=1_000, ge=0, le=1_000_000)
    #: Seconds a result is reused for the same spec and date (0: off).
    cache_seconds: float = Field(default=300.0, ge=0, le=86_400)
    #: Results kept in the cache (the oldest goes first).
    cache_entries: int = Field(default=32, ge=1, le=1_000)
    #: Seconds a screen may run inside a request. A slower one is refused
    #: with ``needs_job`` and runs as the ``screen_run`` job.
    request_seconds: float = Field(default=2.0, gt=0, le=600)
    #: Screen alerts one person may hold, switched off ones included.
    max_alerts: int = Field(default=20, ge=1, le=1_000)
    #: Seconds one screen alert may run before it is cut off and recorded
    #: as an error, so one slow screen never holds up the others.
    alert_seconds: float = Field(default=30.0, gt=0, le=3_600)
    #: Seconds the whole alert run may take. The default fits between the
    #: ``screen_alerts`` job and the tick three minutes later. Alerts it did
    #: not reach say so and go first in the next run.
    alert_run_seconds: float = Field(default=120.0, gt=0, le=86_400)
