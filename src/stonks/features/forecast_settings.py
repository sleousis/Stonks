"""``[forecast]``: where pretrained forecasters run and for how long (owner
decision ADV6). Kept apart from ``features.forecasters`` so loading the
settings never imports the models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ForecastRuntimeSettings(BaseModel):
    """``[forecast]``: where pretrained forecasters run and for how long."""

    model_config = ConfigDict(extra="forbid")

    #: ``auto``: the GPU when free (the assistant first), else the CPU.
    device: Literal["auto", "cpu", "cuda"] = "auto"
    #: Seconds one prediction batch may take before its ticker fails softly.
    batch_seconds: float = Field(default=60.0, gt=0)
    #: The assistant counts as busy this long after its last turn.
    assistant_quiet_seconds: float = Field(default=300.0, ge=0)
