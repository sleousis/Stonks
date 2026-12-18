"""``[lab.verify]`` settings (roadmap 23.9).

Example::

    [lab.verify]
    tolerance = 0.05          # a rerun score may differ by this much
    statuses = ["active"]     # what the weekly lab_verify job re-checks
    keep_snapshots = true     # keep a lake snapshot of every promoted strategy
    snapshot_max_gb = 50      # the most those snapshots may use (owner LAB5)
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class LabVerifySettings(BaseModel):
    """``stonks lab verify`` and the weekly ``lab_verify`` job."""

    model_config = ConfigDict(extra="forbid")

    #: How far a rerun's objective score may drift from the stored one, in
    #: the objective's units (Sharpe for ``sharpe``), before it has moved.
    tolerance: float = Field(default=0.05, ge=0.0)
    #: Registry statuses the weekly job re-checks.
    statuses: list[Literal["active", "shadow"]] = Field(default_factory=lambda: ["active"])
    #: Keep a read-only lake snapshot of every strategy that turns active, so
    #: verify can rescore it on the exact data (REQ-LAB-REPRO-9). A job
    #: takes it after the promotion, and the weekly job takes missing ones.
    keep_snapshots: bool = True
    #: The most the kept snapshots may use (owner LAB5). Over it, retired
    #: strategies' snapshots are removed oldest first, and no new one is
    #: taken while the room is not there; an active one is always kept.
    snapshot_max_gb: float = Field(default=50.0, gt=0.0)
    #: Where they live (default: ``strategy_snapshots`` next to the lake).
    snapshot_dir: Path | None = None

    def snapshot_root(self, lake_path: str | Path) -> Path:
        if self.snapshot_dir is not None:
            return Path(self.snapshot_dir)
        return Path(lake_path).parent / "strategy_snapshots"

    @property
    def snapshot_max_bytes(self) -> int:
        return int(self.snapshot_max_gb * 1024**3)
