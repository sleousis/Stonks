"""Where and how long a forecasting model runs (owner decision ADV6,
REQ-ADV-FCAST-10).

- **Device.** A pretrained model runs on the GPU when one is there and
  free, and on the CPU otherwise. The assistant's local model has
  priority: while it was busy in the last ``assistant_quiet_seconds`` the
  forecasters use the CPU. ``[forecast] device`` pins ``cpu`` or
  ``cuda``; ``auto`` (the default) picks when the model loads, once per
  run, since moving weights between devices mid-run costs more than it
  saves. The GPU is used only when ``gpu_memory_cap_gb`` of it is free,
  and the process is held to that cap. A run that falls back to the CPU
  says why and about how much slower it will be (REQ-ADV-FCAST-18).
- **Weights.** Runs read weights only from the local cache unless
  ``download_weights`` is on (REQ-ADV-FCAST-9). ``pin_weights`` pins the
  revision each model loads, so ``lab verify`` reruns with the weights the
  run recorded (REQ-ADV-FCAST-16).
- **Progress.** :class:`ForecastProgress` puts the first load time of the
  weights and a count of forecast batches on the running job's progress
  (REQ-ADV-FCAST-17).
- **Time budget.** Each prediction (one batch) has ``batch_seconds``. A
  batch past its budget fails that ticker alone: it could not be scored,
  so what is held is held, and the breach is counted and logged. While a slow batch still runs, the next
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
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, TypeVar

from stonks.features.forecast_settings import ForecastRuntimeSettings
from stonks.logging import get_logger

__all__ = [
    "BatchBudget",
    "DeviceChoice",
    "ForecastProgress",
    "ForecastRuntimeSettings",
    "choose_device",
    "model_options",
    "pick_device",
    "pin_weights",
]

_log = get_logger("stonks.features.forecasters.runtime")

T = TypeVar("T")

Device = Literal["cpu", "cuda"]

#: Touched by the assistant on every turn (per machine, like the GPU).
ASSISTANT_MARK = Path(tempfile.gettempdir()) / "stonks-assistant-active.mark"


class DeviceProbe(ABC):
    """What the machine offers now."""

    @abstractmethod
    def gpu_available(self) -> bool:
        """A CUDA GPU is there and its libraries load."""

    @abstractmethod
    def assistant_busy(self, within_seconds: float) -> bool:
        """The assistant ran a turn in the last ``within_seconds``."""

    def gpu_free_gb(self) -> float | None:
        """Free GPU memory in GB, ``None`` when it cannot be read."""
        return None

    def cap_gpu_memory(self, gb: float) -> None:  # noqa: B027 - optional hook
        """Hold this process to ``gb`` of GPU memory (a no-op by default)."""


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

    def gpu_free_gb(self) -> float | None:
        if not _cuda_available():
            return None
        try:
            import torch  # pyright: ignore[reportMissingImports]

            free, _total = torch.cuda.mem_get_info()
            return float(free) / 1e9
        except Exception:  # a driver that cannot say
            return None

    def cap_gpu_memory(self, gb: float) -> None:
        if not _cuda_available():
            return
        try:
            import torch  # pyright: ignore[reportMissingImports]

            total = float(torch.cuda.get_device_properties(0).total_memory) / 1e9
            torch.cuda.set_per_process_memory_fraction(min(1.0, gb / total))
        except Exception as exc:  # never fail a run on the cap itself
            _log.warning("forecast.gpu_cap_failed", error=str(exc))


@lru_cache(maxsize=1)
def _cuda_available() -> bool:
    if importlib.util.find_spec("torch") is None:
        return False
    try:
        import torch  # pyright: ignore[reportMissingImports]

        return bool(torch.cuda.is_available())
    except Exception:  # a broken driver reads as no GPU
        return False


@dataclass(frozen=True)
class DeviceChoice:
    """Where a model runs and, on the CPU, why and how much slower."""

    device: Device
    #: Why the CPU, in plain words (``None`` on the GPU or when pinned).
    reason: str | None = None
    #: About how many times slower than the GPU (``None`` on the GPU).
    slowdown: float | None = None

    def note(self) -> str:
        """One line for logs and progress."""
        if self.device == "cuda":
            return "Forecasts run on the GPU"
        if self.reason is None:
            return "Forecasts run on the CPU"
        return f"Forecasts run on the CPU, about {self.slowdown:g}x slower: {self.reason}"


def choose_device(settings: ForecastRuntimeSettings, probe: DeviceProbe) -> DeviceChoice:
    """``cuda`` when allowed, there, not taken by the assistant and with
    ``gpu_memory_cap_gb`` free; else the CPU with the reason and the
    stated slowdown (REQ-ADV-FCAST-18)."""
    if settings.device == "cpu":
        return DeviceChoice("cpu")
    slow = settings.cpu_slowdown

    if not probe.gpu_available():
        if settings.device == "cuda":
            return DeviceChoice("cpu", "the GPU set in [forecast] is not there", slow)
        return DeviceChoice("cpu")
    if settings.device == "auto" and probe.assistant_busy(settings.assistant_quiet_seconds):
        return DeviceChoice("cpu", "the assistant is using the GPU", slow)
    free = probe.gpu_free_gb()
    if free is not None and free < settings.gpu_memory_cap_gb:
        return DeviceChoice(
            "cpu",
            f"the GPU has {free:.1f} GB free, under the {settings.gpu_memory_cap_gb:g} GB cap",
            slow,
        )
    return DeviceChoice("cuda")


def pick_device(settings: ForecastRuntimeSettings, probe: DeviceProbe) -> Device:
    """The device of :func:`choose_device`."""
    return choose_device(settings, probe).device


#: ``model name -> weights revision`` pinned for the models built here.
_PINNED: ContextVar[Mapping[str, str] | None] = ContextVar("forecast_pinned", default=None)


@contextmanager
def pin_weights(revisions: Mapping[str, str]) -> Iterator[None]:
    """Models named in ``revisions`` load that weights revision inside the
    block (``lab verify`` reruns with the recorded weights)."""
    token = _PINNED.set(dict(revisions))
    try:
        yield
    finally:
        _PINNED.reset(token)


def model_options(
    name: str, settings: ForecastRuntimeSettings, probe: DeviceProbe | None = None
) -> dict[str, Any]:
    """Build options for the named forecaster: a pretrained model gets the
    device picked now, when it loads, cache-only loading unless downloads
    are on, and any pinned revision; baselines take none."""
    from stonks.features.forecasters.registry import get_forecaster_class

    if not getattr(get_forecaster_class(name), "pretrained", False):
        return {}
    machine = probe or MachineProbe()
    choice = choose_device(settings, machine)
    if choice.device == "cuda":
        machine.cap_gpu_memory(settings.gpu_memory_cap_gb)
    _log.info(
        "forecast.device",
        model=name,
        device=choice.device,
        reason=choice.reason,
        slowdown=choice.slowdown,
    )
    if choice.reason is not None:
        _report(choice.note())
    options: dict[str, Any] = {
        "device": choice.device,
        "local_files_only": not settings.download_weights,
    }
    pinned = (_PINNED.get() or {}).get(name)
    if pinned:
        options["revision"] = pinned
    return options


def _report(text: str) -> None:
    """Show ``text`` on the running job's innermost step (no job: nothing)."""
    try:
        from stonks.core.progress import current

        current().detail(text)
    except Exception as exc:  # progress never breaks a forecast
        _log.debug("forecast.progress_failed", error=str(exc))


class ForecastProgress:
    """Tells a running job how its forecasts go (REQ-ADV-FCAST-17): the
    first load time of the weights once, then a count of batches."""

    def __init__(self, model: str, device: str | None = None) -> None:
        self.model = model
        self.where = {"cuda": " on the GPU", "cpu": " on the CPU"}.get(device or "", "")
        self.batches = 0
        self._load_said = False

    def loaded(self, seconds: float | None) -> None:
        if seconds is None or self._load_said:
            return
        self._load_said = True
        _report(f"{self.model} weights loaded in {seconds:.1f} s")

    def batch(self, ticker: str) -> None:
        self.batches += 1
        _report(f"{self.model}{self.where}: forecast batch {self.batches} ({ticker})")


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
