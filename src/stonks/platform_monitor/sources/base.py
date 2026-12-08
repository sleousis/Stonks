"""The ``ResourceSource`` seam: one module per source in this package."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.settings import MonitorSettings

__all__ = ["ResourceSource"]


class ResourceSource(ABC):
    """Reads one kind of resource. ``collect`` must not raise for an
    expected failure: it returns a reading with ``ok=False`` instead. The
    collector still guards against a raise and against a hang."""

    #: Stable key, also the prefix of its metric names.
    key: ClassVar[str]

    def __init__(self, settings: MonitorSettings) -> None:
        self.settings = settings

    @classmethod
    def enabled(cls, settings: MonitorSettings) -> bool:
        """Whether the collector runs this source at all."""
        return True

    @abstractmethod
    def every_seconds(self) -> float:
        """How often the collector runs it."""

    @abstractmethod
    def collect(self, now: float) -> SourceReading:
        """One reading."""

    def close(self) -> None:  # noqa: B027 - optional hook
        """Release anything held (a library handle)."""
