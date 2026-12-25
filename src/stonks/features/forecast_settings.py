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
    #: Fetch missing weights from Hugging Face on first use. Off by default:
    #: a run reads weights only from the local cache and a missing weight
    #: fails fast instead of downloading during a decision (REQ-ADV-FCAST-9).
    download_weights: bool = False
    #: The most GPU memory (GB) a forecasting model may take. The GPU is used
    #: only when this much is free, and the process is held to it
    #: (REQ-ADV-FCAST-18).
    gpu_memory_cap_gb: float = Field(default=4.0, gt=0)
    #: About how many times slower a model runs on the CPU than on the GPU,
    #: stated when a run falls back to the CPU (REQ-ADV-FCAST-18).
    cpu_slowdown: float = Field(default=5.0, ge=1)
