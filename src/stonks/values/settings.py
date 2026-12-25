"""``[studio]``: block values (FLOW12) and the cost of a test (REQ-FLOW-LIMIT-2)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class ValuesSettings(BaseModel):
    """How block values are worked out (REQ-FLOW-LIVE-6, -7, -9, -10)."""

    model_config = ConfigDict(extra="forbid")

    #: The worker's memory cap. Past it the OS stops the worker, the preview
    #: in flight says so, and the next one starts a fresh worker.
    memory_mb: int = Field(default=1536, ge=256, le=65536)
    #: The worker may take this long to start. A preview waits for it, and its
    #: own time limit starts after it.
    start_seconds: float = Field(default=60.0, gt=0, le=600)
    #: Every preview ends within this many seconds, finished or not.
    hard_limit_seconds: float = Field(default=10.0, gt=0, le=120)
    #: A replaced preview that has not stopped by then has its worker stopped.
    cancel_seconds: float = Field(default=1.0, gt=0, le=10)
    #: A request waits this long before it answers "waiting for a free moment".
    wait_seconds: float = Field(default=3.0, ge=0, le=30)
    #: Previews pause while free memory is under this many GB.
    min_free_memory_gb: float = Field(default=2.0, ge=0)
    #: Bars of each name shown and replayed: about two years of days.
    shown_bars: int = Field(default=500, ge=50, le=2000)
    #: Names the server picks for the counts.
    sample_names: int = Field(default=20, ge=1, le=100)
    #: Names a trader may add of their own.
    own_names: int = Field(default=5, ge=0, le=20)
    #: A finished answer is kept this long for a repeated request.
    keep_answers_seconds: float = Field(default=120.0, ge=0, le=3600)
    #: "Why did it buy this?" on a trade of a test reads the test's own names,
    #: at most this many (REQ-FLOW-TRACE-2). Past it the sample stands in.
    trace_names: int = Field(default=60, ge=1, le=500)


class CostLimits(BaseModel):
    """What a Studio test of a strategy may cost before it starts
    (REQ-FLOW-LIMIT-2)."""

    model_config = ConfigDict(extra="forbid")

    #: A test estimated above this many seconds is not started: Stonks
    #: offers fewer names or a lab job instead. 0 turns the check off.
    max_seconds: float = Field(default=120.0, ge=0)
    #: Seconds per name and bar of a plain rule, and on top per block and
    #: per bar of the longest window, measured with ``tools.benchmark``.
    seconds_per_name_bar: float = Field(default=0.0004, gt=0)
    seconds_per_block: float = Field(default=0.00004, ge=0)
    seconds_per_window_bar: float = Field(default=0.000001, ge=0)
    #: A quick test reads at most this many names over this many years up
    #: to the practice end (REQ-FLOW-TEST-1).
    quick_names: int = Field(default=20, ge=1, le=100)
    quick_years: int = Field(default=5, ge=1, le=20)


class StudioSettings(BaseModel):
    """``[studio]``."""

    model_config = ConfigDict(extra="forbid")

    values: ValuesSettings = ValuesSettings()
    tests: CostLimits = CostLimits()
