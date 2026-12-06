"""Where and how long a forecasting model runs (owner decision ADV6,
REQ-ADV-FCAST-10).

- **Device.** A pretrained model runs on the GPU when one is there and
  free, and on the CPU otherwise. The assistant's local model has
  priority: while it was busy in the last ``assistant_quiet_seconds`` the
  forecasters use the CPU. ``[forecast] device`` pins ``cpu`` or
  ``cuda``; ``auto`` (the default) picks when the model loads, once per
  run, since moving weights between devices mid-run costs more than it
  saves.
- **Time budget.** Each prediction (one batch) has ``batch_seconds``. A
  batch past its budget fails that ticker softly: no signal for it, the
  breach counted and logged. While a slow batch still runs, the next
  ticker fails at once instead of queueing behind it.

:class:`DeviceProbe` is the seam: :class:`MachineProbe` asks torch for a
GPU and reads the assistant's activity mark, a file the assistant touches
on every turn. The mark is per machine, as the GPU is.
"""

from __future__ import annotations

import importlib.util
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from stonks.logging import get_logger

_log = get_logger("stonks.features.forecasters.runtime")

T = TypeVar("T")

Device = Literal["cpu", "cuda"]

#: Touched by the assistant on every turn (per machine, like the GPU).
ASSISTANT_MARK = Path(tempfile.gettempdir()) / "stonks-assistant-active.mark"


class ForecastRuntimeSettings(BaseModel):
    """``[forecast]``: where pretrained forecasters run and for how long."""

    model_config = ConfigDict(extra="forbid")

    #: ``auto``: the GPU when free (the assistant first), else the CPU.
    device: Literal["auto", "cpu", "cuda"] = "auto"
    #: Seconds one prediction batch may take before its ticker fails softly.
    batch_seconds: float = Field(default=60.0, gt=0)
    #: The assistant counts as busy this long after its last turn.
    assistant_quiet_seconds: float = Field(default=300.0, ge=0)


class DeviceProbe(ABC):
    """What the machine offers now."""

    @abstractmethod
    def gpu_available(self) -> bool:
        """A CUDA GPU is there and its libraries load."""

    @abstractmethod
    def assistant_busy(self, within_seconds: float) -> bool:
        """The assistant ran a turn in the last ``within_seconds``."""


def mark_assistant_active(path: Path | None = None) -> None:
    """The assistant is at work now (it has the GPU first). Never raises."""
    target = path or ASSISTANT_MARK
    try:
        target.touch()
    except OSError as exc:
        _log.warning("forecast.assistant_mark_failed", error=str(exc))


class MachineProbe(DeviceProbe):
    def __init__(self, mark: Path | None = None, now: Callable[[], float] = time.time) -> None:
        self._mark = mark or ASSISTANT_MARK
        self._now = now

    def gpu_available(self) -> bool:
        return _cuda_available()

    def assistant_busy(self, within_seconds: float) -> bool:
        try:
            seen = self._mark.stat().st_mtime
        except OSError:
            return False
        return self._now() - seen < within_seconds


@lru_cache(maxsize=1)
def _cuda_available() -> bool:
    if importlib.util.find_spec("torch") is None:
        return False
    try:
        import torch  # pyright: ignore[reportMissingImports]

        return bool(torch.cuda.is_available())
    except Exception:  # a broken driver reads as no GPU
        return False


def pick_device(settings: ForecastRuntimeSettings, probe: DeviceProbe) -> Device:
    """``cuda`` when allowed, there and not taken by the assistant."""
    if settings.device == "cpu":
        return "cpu"
    if not probe.gpu_available():
        return "cpu"
    if settings.device == "cuda":
        return "cuda"
    return "cpu" if probe.assistant_busy(settings.assistant_quiet_seconds) else "cuda"


def model_options(
    name: str, settings: ForecastRuntimeSettings, probe: DeviceProbe | None = None
) -> dict[str, str]:
    """Build options for the named forecaster: a pretrained model gets the
    device picked now, when it loads; baselines take none."""
    from stonks.features.forecasters.registry import get_forecaster_class

    if not getattr(get_forecaster_class(name), "pretrained", False):
        return {}
    device = pick_device(settings, probe or MachineProbe())
    _log.info("forecast.device", model=name, device=device)
    return {"device": device}


@dataclass
class BudgetStats:
    calls: int = 0
    breaches: int = 0
    #: Tickers that failed because an earlier batch was still running.
    busy: int = 0
    failed_tickers: list[str] = field(default_factory=list)


class BatchBudget:
    """Runs one prediction at a time under ``seconds``. A breach returns
    ``None`` and is counted; the slow call finishes in the background and
    the next call fails at once until it has."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self.stats = BudgetStats()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="forecast")
        self._running: Future[object] | None = None
        self._lock = threading.Lock()

    def run(self, key: str, fn: Callable[[], T]) -> T | None:
        with self._lock:
            self.stats.calls += 1
            if self._running is not None and not self._running.done():
                self.stats.busy += 1
                self.stats.failed_tickers.append(key)
                _log.warning("forecast.budget_busy", ticker=key)
                return None
            future: Future[T] = self._pool.submit(fn)
            self._running = future  # type: ignore[assignment]
        try:
            return future.result(timeout=self.seconds)
        except FutureTimeout:
            with self._lock:
                self.stats.breaches += 1
                self.stats.failed_tickers.append(key)
            _log.warning("forecast.budget_breached", ticker=key, seconds=self.seconds)
            return None

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


@lru_cache(maxsize=1)
def runtime_settings() -> ForecastRuntimeSettings:
    """``[forecast]`` from the settings files (defaults when unreadable)."""
    try:
        from stonks.config import load_settings

        return load_settings().forecast
    except Exception as exc:
        _log.warning("forecast.settings_unreadable", error=str(exc))
        return ForecastRuntimeSettings()
