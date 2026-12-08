"""The GPU: use, VRAM, temperature and power of every NVIDIA card.

NVML (``pynvml`` from ``nvidia-ml-py``) when installed, else
``nvidia-smi`` run with no window. Both report the whole card: per-container
VRAM is not proven on WSL2, so none is claimed."""

from __future__ import annotations

import contextlib
import shutil
from collections.abc import Callable
from typing import Any

from stonks.platform_monitor.hidden import run_hidden
from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.sources.base import ResourceSource

__all__ = ["GpuSource", "NvidiaSmiReader", "NvmlReader", "parse_nvidia_smi"]

MB = 1024**2

#: One card: ``{"util_pct", "vram_used_mb", "vram_total_mb", "temp_c", "power_w"}``.
type CardReader = Callable[[], list[dict[str, float | None]]]

_SMI_QUERY = "utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw"


def _num(text: str) -> float | None:
    text = text.strip()
    try:
        return float(text)
    except ValueError:
        return None  # "[N/A]", "[Not Supported]"


def parse_nvidia_smi(output: str) -> list[dict[str, float | None]]:
    cards: list[dict[str, float | None]] = []
    for line in output.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 5:
            continue
        util, used, total, temp, power = (_num(p) for p in parts)
        cards.append(
            {
                "util_pct": util,
                "vram_used_mb": used,
                "vram_total_mb": total,
                "temp_c": temp,
                "power_w": power,
            }
        )
    return cards


class NvidiaSmiReader:
    def __init__(self, exe: str, timeout: float) -> None:
        self.exe = exe
        self.timeout = timeout

    def __call__(self) -> list[dict[str, float | None]]:
        done = run_hidden(
            [self.exe, f"--query-gpu={_SMI_QUERY}", "--format=csv,noheader,nounits"],
            timeout=self.timeout,
        )
        if done.returncode != 0:
            raise OSError(f"nvidia-smi exited {done.returncode}")
        return parse_nvidia_smi(done.stdout)


class NvmlReader:
    def __init__(self, nvml: Any) -> None:
        self.nvml = nvml
        nvml.nvmlInit()

    def __call__(self) -> list[dict[str, float | None]]:
        nvml = self.nvml
        cards: list[dict[str, float | None]] = []
        for index in range(nvml.nvmlDeviceGetCount()):
            handle = nvml.nvmlDeviceGetHandleByIndex(index)
            card: dict[str, float | None] = {}
            try:
                card["util_pct"] = float(nvml.nvmlDeviceGetUtilizationRates(handle).gpu)
            except nvml.NVMLError:
                card["util_pct"] = None
            mem = nvml.nvmlDeviceGetMemoryInfo(handle)
            card["vram_used_mb"] = mem.used / MB
            card["vram_total_mb"] = mem.total / MB
            try:
                card["temp_c"] = float(
                    nvml.nvmlDeviceGetTemperature(handle, nvml.NVML_TEMPERATURE_GPU)
                )
            except nvml.NVMLError:
                card["temp_c"] = None
            try:
                card["power_w"] = nvml.nvmlDeviceGetPowerUsage(handle) / 1000.0
            except nvml.NVMLError:
                card["power_w"] = None
            cards.append(card)
        return cards

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.nvml.nvmlShutdown()


def _default_reader(timeout: float) -> CardReader | None:
    try:
        import pynvml  # type: ignore[import-not-found]

        return NvmlReader(pynvml)
    except Exception:
        pass
    exe = shutil.which("nvidia-smi")
    if exe:
        return NvidiaSmiReader(exe, timeout)
    return None


class GpuSource(ResourceSource):
    key = "gpu"

    def __init__(self, settings: Any, reader: CardReader | None = None) -> None:
        super().__init__(settings)
        self.reader = (
            reader if reader is not None else _default_reader(settings.source_timeout_seconds)
        )

    @classmethod
    def enabled(cls, settings: Any) -> bool:
        return settings.gpu != "off"

    def every_seconds(self) -> float:
        return self.settings.gpu_every_seconds

    def collect(self, now: float) -> SourceReading:
        if self.reader is None:
            return SourceReading(
                source=self.key,
                measured_at=now,
                ok=self.settings.gpu != "on",
                available=False,
                error="no NVIDIA driver tools found" if self.settings.gpu == "on" else None,
            )
        try:
            cards = self.reader()
        except Exception as exc:  # OSError, a timeout, NVMLError and friends
            return SourceReading(
                source=self.key, measured_at=now, ok=False, error=type(exc).__name__
            )
        if not cards:
            return SourceReading(
                source=self.key, measured_at=now, ok=self.settings.gpu != "on", available=False
            )
        metrics: dict[str, float] = {}
        worst_vram: float | None = None
        hottest: float | None = None
        for index, card in enumerate(cards):
            used, total = card.get("vram_used_mb"), card.get("vram_total_mb")
            for name, value in card.items():
                if value is not None:
                    metrics[f"gpu.{index}.{name}"] = float(value)
            if used is not None and total:
                pct = 100.0 * used / total
                metrics[f"gpu.{index}.vram_used_pct"] = pct
                worst_vram = pct if worst_vram is None else max(worst_vram, pct)
            temp = card.get("temp_c")
            if temp is not None:
                hottest = temp if hottest is None else max(hottest, temp)
        if worst_vram is not None:
            metrics["gpu.vram_used_pct"] = worst_vram
        if hottest is not None:
            metrics["gpu.temp_c"] = hottest
        return SourceReading(
            source=self.key,
            measured_at=now,
            metrics=metrics,
            detail={"cards": cards, "per_container_vram": "not measured: VM total only"},
        )

    def close(self) -> None:
        closer = getattr(self.reader, "close", None)
        if callable(closer):
            closer()
