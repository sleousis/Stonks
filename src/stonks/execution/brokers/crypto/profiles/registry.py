"""The checked list of crypto exchanges, found by looking in this package.

``@register_exchange("kraken")`` on a profile class in a module here is all
it takes. A profile whose legal entity or register row is missing is
refused, so an unchecked exchange never becomes a connection.
"""

from __future__ import annotations

from collections.abc import Callable

from stonks.core.discovery import import_once, register_into
from stonks.execution.brokers.crypto.profiles.base import ExchangeProfile

_EXCHANGES: dict[str, type[ExchangeProfile]] = {}


def register_exchange(name: str) -> Callable[[type[ExchangeProfile]], type[ExchangeProfile]]:
    def decorate(cls: type[ExchangeProfile]) -> type[ExchangeProfile]:
        if not name or name != name.lower() or not name.replace("_", "").isalnum():
            raise ValueError(f"bad exchange name {name!r}")
        problem = cls().problem()
        if problem is not None:
            raise ValueError(f"exchange {name!r} cannot be registered: {problem}")
        register_into(_EXCHANGES, name, cls, what="exchange")
        cls.name = name
        return cls

    return decorate


def exchange_profiles() -> dict[str, type[ExchangeProfile]]:
    """Every checked exchange by name."""
    import_once("stonks.execution.brokers.crypto.profiles", skip=("base", "registry"))
    return dict(sorted(_EXCHANGES.items()))
