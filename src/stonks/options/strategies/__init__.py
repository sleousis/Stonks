"""The options strategy catalog (roadmap 17.5).

Every concrete :class:`~stonks.options.strategy.OptionStrategy` defined in
a public module of this package, keyed by ``id``. A new strategy is one
new module; nothing central is edited. None of them runs in the tick:
they are research strategies for the options backtest and its validation.
"""

from __future__ import annotations

from stonks.core.discovery import discover_classes
from stonks.options.strategy import OptionStrategy


def option_strategy_catalog() -> dict[str, type[OptionStrategy]]:
    import stonks.options.strategies as package

    found = discover_classes(package, OptionStrategy, "id", skip=(), what="options strategy")
    return dict(sorted(found.items()))


def resolve_option_strategy(name: str) -> type[OptionStrategy]:
    catalog = option_strategy_catalog()
    if name in catalog:
        return catalog[name]
    raise ValueError(f"unknown options strategy {name!r}; choose one of {sorted(catalog)}")
