"""``[sandbox]`` settings: the limits a code strategy runs under
(REQ-STRAT-CODE-6, REQ-STRAT-CODE-7, docs/security.md#code-strategies)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["SandboxSettings"]


class SandboxSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The sandbox kind. ``subprocess`` is the only one today: a locked-down
    #: Python worker process per code strategy class.
    kind: Literal["subprocess"] = "subprocess"
    #: Memory the worker may commit, in MB (a Windows job object, or
    #: ``RLIMIT_AS`` on Linux and macOS).
    memory_mb: int = Field(default=2048, ge=256, le=65_536)
    #: CPU seconds the worker may use over its whole life.
    cpu_seconds: int = Field(default=3600, ge=5, le=86_400)
    #: Wall seconds one call (a smoke run step, a score, a decision) may take
    #: before the worker is stopped and the call fails (REQ-STRAT-CODE-6).
    call_timeout_seconds: float = Field(default=60.0, ge=1.0, le=3600.0)
    #: Wall seconds a ``fit`` call may take.
    fit_timeout_seconds: float = Field(default=600.0, ge=1.0, le=86_400.0)
    #: Wall seconds a whole smoke run may take. Past it the run is stopped
    #: and reported (REQ-STRAT-CODE-6).
    smoke_timeout_seconds: float = Field(default=60.0, ge=1.0, le=3600.0)
    #: Wall seconds a whole backtest of a code strategy may take.
    backtest_timeout_seconds: float = Field(default=3600.0, ge=1.0, le=604_800.0)
    #: Wall seconds a whole lab run of a code strategy may take.
    lab_run_timeout_seconds: float = Field(default=21_600.0, ge=1.0, le=604_800.0)
    #: Wall seconds the worker may take to start and load the module.
    start_timeout_seconds: float = Field(default=60.0, ge=1.0, le=600.0)
    #: The largest message the worker may send back, in MB.
    max_message_mb: int = Field(default=64, ge=1, le=1024)
    #: The largest strategy artifact (``save``) the worker may hand back, in MB.
    max_artifact_mb: int = Field(default=64, ge=1, le=1024)
