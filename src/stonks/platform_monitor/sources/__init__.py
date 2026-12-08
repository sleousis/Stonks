"""Resource sources, discovered from this package: a new source is one new
module with one :class:`ResourceSource` subclass. No list is edited."""

from __future__ import annotations

import importlib
import inspect
import pkgutil

from stonks.platform_monitor.sources.base import ResourceSource

__all__ = ["ResourceSource", "discover_sources"]


def discover_sources() -> dict[str, type[ResourceSource]]:
    """Every concrete source class by key."""
    found: dict[str, type[ResourceSource]] = {}
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_") or info.name == "base":
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if (
                issubclass(obj, ResourceSource)
                and obj is not ResourceSource
                and not inspect.isabstract(obj)
                and obj.__module__ == module.__name__
            ):
                if obj.key in found:
                    raise RuntimeError(f"two sources share the key {obj.key!r}")
                found[obj.key] = obj
    return dict(sorted(found.items()))
