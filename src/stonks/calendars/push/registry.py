"""Calendar push provider registry: every :class:`CalendarPushProvider`
subclass with a ``name`` in a public module of this package."""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from functools import cache

from stonks.calendars import push as _package
from stonks.calendars.push.base import CalendarPushProvider

_SKIPPED = frozenset({"base", "registry", "settings"})


@cache
def provider_classes() -> dict[str, type[CalendarPushProvider]]:
    found: dict[str, type[CalendarPushProvider]] = {}
    for info in pkgutil.iter_modules(_package.__path__):
        if info.name.startswith("_") or info.name in _SKIPPED:
            continue
        module = importlib.import_module(f"{_package.__name__}.{info.name}")
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if (
                cls.__module__ == module.__name__
                and issubclass(cls, CalendarPushProvider)
                and not inspect.isabstract(cls)
                and cls.name
            ):
                if cls.name in found:
                    raise ValueError(f"two calendar push providers are named {cls.name!r}")
                found[cls.name] = cls
    return dict(sorted(found.items()))


def provider_names() -> list[str]:
    return list(provider_classes())
