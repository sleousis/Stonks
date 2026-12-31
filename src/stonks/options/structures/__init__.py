"""The structure registry (roadmap 17.5, design section 6).

A structure turns an :class:`~stonks.options.strategy.OptionIntent` into a
:class:`~stonks.options.orders.ComboOrder`, picking its contracts from the
day's chain with a :class:`~stonks.options.selector.LegSelector`. Every
module in this package is imported on the first lookup and each function
decorated with ``@register_structure(name, params=..., holds_shares=...)``
joins the registry with the facts the payoff view needs, so a new structure
is one new module.

A builder returns ``None`` when the chain cannot supply the legs (no
expiry in the window, no liquid strike): the intent is then skipped and
logged, never filled at a guess.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from stonks.core.discovery import import_once, register_into
from stonks.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from stonks.options.orders import ComboOrder
    from stonks.options.selector import LegSelector
    from stonks.options.strategy import OptionDecisionContext, OptionIntent

_log = get_logger("stonks.options.structures")


@dataclass(frozen=True)
class BuildRequest:
    intent: OptionIntent
    ctx: OptionDecisionContext
    selector: LegSelector
    client_id: str
    strategy_id: str | None = None


Builder = Callable[[BuildRequest], "ComboOrder | None"]


@dataclass(frozen=True)
class Structure:
    """One registered structure: its builder and what others must know."""

    name: str
    build: Builder
    #: The settings a person picks it by, read from the intent.
    params: tuple[str, ...]
    #: Written against shares held, so its payoff includes one contract's
    #: worth of them (a covered call is shares plus a short call).
    holds_shares: bool
    #: Exits a position group rather than opening one.
    exits: bool = False


_STRUCTURES: dict[str, Structure] = {}
#: The builders by name, which the duplicate rule compares.
_BUILDERS: dict[str, Builder] = {}


def register_structure(
    name: str, *, params: tuple[str, ...], holds_shares: bool, exits: bool = False
) -> Callable[[Builder], Builder]:
    """``params`` and ``holds_shares`` have no default: a structure that
    left one out would show a wrong payoff."""

    def add(fn: Builder) -> Builder:
        register_into(_BUILDERS, name, fn, what="structure")
        _STRUCTURES[name] = Structure(name, fn, params, holds_shares, exits)
        return fn

    return add


def structures() -> dict[str, Structure]:
    import_once("stonks.options.structures", skip=())
    return dict(sorted(_STRUCTURES.items()))


def build(request: BuildRequest) -> ComboOrder | None:
    registry = structures()
    name = request.intent.structure
    if name not in registry:
        raise ValueError(f"unknown structure {name!r}; choose one of {sorted(registry)}")
    combo = registry[name].build(request)
    if combo is None:
        _log.info(
            "options.structure.skipped",
            structure=name,
            underlying=request.intent.underlying,
            as_of=str(request.ctx.as_of),
        )
    return combo
