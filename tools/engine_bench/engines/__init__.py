"""Benchmarked engines, discovered from this package: a new engine is one
new module with one :class:`~tools.engine_bench.engines.base.Engine`."""

from __future__ import annotations

import importlib
import inspect
import pkgutil

from tools.engine_bench.engines.base import Engine

__all__ = ["Engine", "engines"]


def engines() -> dict[str, Engine]:
    """Every engine by name, in table order."""
    found: list[Engine] = []
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_") or info.name == "base":
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if issubclass(cls, Engine) and cls is not Engine and cls.__module__ == module.__name__:
                found.append(cls())
    found.sort(key=lambda e: (e.order, e.name))
    return {e.name: e for e in found}
