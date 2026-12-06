"""Status probes are discovered from :mod:`stonks.app.status_board.probes`:
a new component is one decorated function in one module there.

A probe reads one component and returns a :class:`ProbeResult`. It may be
slow or raise: the board runs it on a background thread, waits at most
``[status_board] response_budget_seconds`` and otherwise serves its last
result (P49). Its ``message`` is a fixed sentence: never a name, an id, a
ticker, an amount, a count, a path or error text.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Callable, MutableMapping
from dataclasses import dataclass
from datetime import datetime
from types import ModuleType
from typing import TYPE_CHECKING, Any

from stonks.app.status_board.models import ComponentGroup, ComponentState
from stonks.status_board.settings import StatusBoardConfig

if TYPE_CHECKING:
    from stonks.config import Settings

__all__ = [
    "Probe",
    "ProbeEnv",
    "ProbeResult",
    "discover_probes",
    "registered_probes",
    "status_probe",
]


@dataclass(frozen=True)
class ProbeResult:
    state: ComponentState
    message: str


@dataclass
class ProbeEnv:
    """What a probe reads: the app's services, the effective settings, the
    time of the check and a scratch dict the probe keeps between checks."""

    services: Any
    settings: Settings
    now: datetime
    memory: dict[str, Any]

    @property
    def config(self) -> StatusBoardConfig:
        return self.settings.status_board


ProbeFn = Callable[[ProbeEnv], ProbeResult]


@dataclass(frozen=True)
class Probe:
    key: str
    name: str
    group: ComponentGroup
    order: int
    read: ProbeFn
    #: The ``[status_board]`` field that says how long a reading is served
    #: before a new check (slow reads such as the lake use a longer one).
    refresh: str = "refresh_seconds"
    #: The state shown while the probe's last check failed. ``unknown`` by
    #: default; ``down`` where a failed check means the part is broken (a
    #: store that cannot be read).
    on_error: ComponentState = "unknown"


_PROBES: dict[str, Probe] = {}


def status_probe(
    key: str,
    *,
    name: str,
    group: ComponentGroup,
    order: int,
    refresh: str = "refresh_seconds",
    on_error: ComponentState = "unknown",
    registry: MutableMapping[str, Probe] | None = None,
) -> Callable[[ProbeFn], ProbeFn]:
    """Register ``fn`` as the probe of component ``key`` (unique)."""
    if refresh not in StatusBoardConfig.model_fields:
        raise ValueError(f"status probe {key!r}: no [status_board] {refresh}")
    target = _PROBES if registry is None else registry

    def add(fn: ProbeFn) -> ProbeFn:
        existing = target.get(key)
        if existing is not None and (existing.read.__module__, existing.read.__qualname__) != (
            fn.__module__,
            fn.__qualname__,
        ):
            raise ValueError(f"status probe {key!r} is registered twice")
        target[key] = Probe(
            key=key,
            name=name,
            group=group,
            order=order,
            read=fn,
            refresh=refresh,
            on_error=on_error,
        )
        return fn

    return add


def discover_probes(package: ModuleType) -> None:
    """Import every public module of ``package`` so its probes register."""
    for info in pkgutil.iter_modules(package.__path__):
        if not info.name.startswith("_"):
            importlib.import_module(f"{package.__name__}.{info.name}")


def registered_probes() -> list[Probe]:
    """Every probe in the probes package, by ``order`` then key."""
    import stonks.app.status_board.probes as package

    discover_probes(package)
    return sorted(_PROBES.values(), key=lambda p: (p.order, p.key))
