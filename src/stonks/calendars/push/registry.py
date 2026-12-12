"""Calendar push provider registry: every :class:`CalendarPushProvider`
subclass with a ``name`` in a public module of this package."""

from __future__ import annotations

from functools import cache

from stonks.calendars import push as _package
from stonks.calendars.push.base import CalendarPushProvider
from stonks.core.discovery import discover_classes

_SKIPPED = frozenset({"base", "registry", "settings"})


@cache
def provider_classes() -> dict[str, type[CalendarPushProvider]]:
    found = discover_classes(
        _package,
        CalendarPushProvider,
        "name",
        skip=_SKIPPED,
        require_key=False,
        what="calendar push provider",
    )
    return dict(sorted(found.items()))


def provider_names() -> list[str]:
    return list(provider_classes())
