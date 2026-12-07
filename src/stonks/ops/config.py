"""Backup settings (``[backup]``, roadmap 12.4), mounted as
``Settings.backup``."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class BackupRetention(BaseModel):
    """Grandfather-father-son retention: keep the newest backup of each of
    the last ``daily`` days, ``weekly`` ISO weeks and ``monthly`` months
    that have backups. The newest backup is always kept."""

    model_config = ConfigDict(extra="forbid")

    daily: int = Field(default=7, ge=0)
    weekly: int = Field(default=4, ge=0)
    monthly: int = Field(default=12, ge=0)


class BackupConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Where local backups go. None: a ``backups`` folder next to the lake.
    dir: Path | None = None
    retention: BackupRetention = Field(default_factory=BackupRetention)


class CrashWatchConfig(BaseModel):
    """``[crash_watch]``: alert the admins when ``stonks serve`` keeps
    crashing (REQ-OPS-DEP-26). The Windows service restarts the app after
    every crash without a limit, so a crash loop must still reach someone."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    #: Crashes within ``window_minutes`` that send the alert.
    threshold: int = Field(default=3, ge=1)
    window_minutes: int = Field(default=60, gt=0)
