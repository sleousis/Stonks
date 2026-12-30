"""The stored universe a strategy chooses from (REQ-FLOW-BLOCK-20, FLOW20).

Most strategies trade the one list of the daily trading run. A strategy
drawn on a stored universe was tested on the members of that universe, so
the run scores it over those members on the day, and over nothing else. The
other strategies never see its names.

:func:`own_lists` resolves them once, before the run starts, so the bars a
scheduled run waits for, the prices a book reads and the names the ranker
scores all come from one answer.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from stonks.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from stonks.registry.store import StrategyRegistry
    from stonks.store.state import SqliteState

__all__ = ["OwnList", "names_of", "own_lists", "own_universe", "own_universe_ids"]

_log = get_logger("stonks.production.own_lists")

#: Statuses the trading run scores.
_SCORED = ("active", "shadow")


@dataclass(frozen=True)
class OwnList:
    universe_id: str
    #: Every member on the day: what a score compares a name with.
    names: tuple[str, ...]
    #: The members this run scores and may trade: all of them, or the ones
    #: a run over a few tickers or one asset class asked for.
    asked: tuple[str, ...]


def own_universe(class_path: str, params: Mapping[str, Any]) -> str | None:
    """The stored universe the strategy ``class_path`` built with ``params``
    chooses from, looking through wrappers, or ``None`` for the daily list."""
    from stonks.strategies._wrapping import resolve_inner_strategy_class
    from stonks.strategies.rules.meaning import rule_inside

    if "universe_id" not in repr(params):
        return None  # nearly every strategy: nothing to load
    try:
        inside = rule_inside(resolve_inner_strategy_class(class_path), params)
    except ValueError:
        return None
    if inside is None:
        return None
    named = inside.spec["universe"].get("universe_id")
    return named if isinstance(named, str) and named else None


def own_universe_ids(state: SqliteState) -> list[str]:
    """The stored universes the strategies that are scored daily choose from."""
    import json

    rows = state.sql(
        "SELECT class_path, params_json FROM strategies"
        " WHERE status IN ('active', 'shadow') AND params_json LIKE '%universe_id%' ORDER BY id"
    )
    found = (own_universe(r["class_path"], json.loads(r["params_json"] or "{}")) for r in rows)
    return list(dict.fromkeys(u for u in found if u))


def own_lists(
    registry: StrategyRegistry,
    lake: Any,
    as_of: date,
    *,
    tickers: Collection[str] | None = None,
    asset_class: str | None = None,
) -> dict[str, OwnList]:
    """``{strategy_id: its list}`` for every scored strategy with one.
    ``tickers`` and ``asset_class`` narrow what is asked for, never what the
    list holds. A universe with no members on the day gives an empty list:
    the ranker then reports the strategy as not scored, so what it holds
    stays, and never reads it as "no opinion"."""
    out: dict[str, OwnList] = {}
    members: dict[str, tuple[str, ...]] = {}
    for handle in registry.list_all():
        if handle.status not in _SCORED:
            continue
        universe_id = own_universe(handle.class_path, handle.params)
        if universe_id is None:
            continue
        if universe_id not in members:
            members[universe_id] = _members(lake, universe_id, as_of)
        names = members[universe_id]
        asked: Iterable[str] = names
        if tickers is not None:
            asked = [t for t in names if t in set(tickers)]
        if asset_class is not None:
            classes = lake.get_asset_classes(list(names)) if names else {}
            asked = [t for t in asked if classes.get(t) == asset_class]
        out[handle.id] = OwnList(universe_id, names, tuple(asked))
    return out


def names_of(
    lists: Mapping[str, OwnList], strategy_ids: Collection[str] | None = None
) -> list[str]:
    """What this run asks for from the lists of ``strategy_ids`` (default: all)."""
    chosen: Sequence[OwnList] = [
        own for sid, own in lists.items() if strategy_ids is None or sid in strategy_ids
    ]
    return list(dict.fromkeys(t for own in chosen for t in own.asked))


def _members(lake: Any, universe_id: str, as_of: date) -> tuple[str, ...]:
    from stonks.production.universe import resolve_tick_universe

    try:
        found = tuple(resolve_tick_universe(lake, universe_id, as_of))
    except KeyError:
        found = ()
    if not found:
        _log.warning("tick.own_list_empty", universe_id=universe_id, as_of=as_of.isoformat())
    return found
