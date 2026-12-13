"""The service level seam: one subclass per target, in :mod:`stonks.slo.levels`."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, ClassVar

from stonks.slo.settings import SloSettings

if TYPE_CHECKING:
    from stonks.config import Settings

__all__ = ["ServiceLevel", "SloContext", "Tally"]


@dataclass(frozen=True)
class Tally:
    """How much was good out of how much was judged, in the level's unit."""

    good: float = 0.0
    total: float = 0.0

    def __add__(self, other: Tally) -> Tally:
        return Tally(self.good + other.good, self.total + other.total)

    @property
    def bad(self) -> float:
        return max(0.0, self.total - self.good)

    @property
    def share(self) -> float | None:
        return self.good / self.total if self.total else None


@dataclass(frozen=True)
class SloContext:
    """What a level reads: the state store, the settings and the time."""

    state: Any
    settings: Settings
    now: datetime

    @property
    def config(self) -> SloSettings:
        return self.settings.slo


class ServiceLevel(ABC):
    """One promise. ``measure`` judges a window, ``ahead`` says how much is
    still to come, so a quarter's budget is a share of the whole quarter."""

    key: ClassVar[str]
    name: ClassVar[str]
    #: What is counted: ``sessions``, ``minutes`` or ``alerts``.
    unit: ClassVar[str]
    order: ClassVar[int]
    #: The smallest error budget, for levels whose volume is not known ahead.
    min_budget: ClassVar[float] = 0.0

    @abstractmethod
    def objective(self, ctx: SloContext) -> float:
        """The target share, between 0 and 1."""

    @abstractmethod
    def promise(self, ctx: SloContext) -> str:
        """The target in one plain sentence."""

    def off(self, ctx: SloContext) -> bool:
        """True when this install does not do what the level measures."""
        return False

    @abstractmethod
    def measure(self, ctx: SloContext, start: datetime, end: datetime) -> Tally:
        """What ``start`` to ``end`` held, as known at ``ctx.now``. Time
        before the first reading is never counted."""

    def ahead(self, ctx: SloContext, end: datetime) -> float:
        """Units expected from now to ``end``, 0 when it cannot be known."""
        return 0.0
