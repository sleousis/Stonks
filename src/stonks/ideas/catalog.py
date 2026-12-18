"""The built-in ideas (REQ-LEAD-IDEA-1): read from ``builtin.toml``.

An idea is one catalogued strategy with fixed params and the names it
trades, plus what a person needs to judge it: the hypothesis and the family
from the strategy's own card (P1), a named source and the market in which it
fails. Adding an idea is one table in the file, and nothing else changes.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from stonks.strategies.base import AlphaFamily, strategy_metadata

#: The catalogue shipped with Stonks.
BUILTIN_FILE = Path(__file__).with_name("builtin.toml")


@dataclass(frozen=True)
class Idea:
    id: str
    title: str
    #: A strategy id from :func:`stonks.lab.catalog.strategy_catalog`.
    strategy: str
    hypothesis: str
    family: AlphaFamily
    source: str
    fails_in: str
    params: Mapping[str, Any] = field(default_factory=dict[str, Any])
    #: The names it trades. Exactly one of ``tickers`` and ``universe_id``.
    tickers: tuple[str, ...] = ()
    #: A stored universe (point in time, delisted names included, P14).
    universe_id: str | None = None


@cache
def builtin_ideas() -> tuple[Idea, ...]:
    """The shipped ideas, in file order (by family, never by result)."""
    return load_ideas(BUILTIN_FILE)


def load_ideas(path: Path) -> tuple[Idea, ...]:
    """The ideas of a catalogue file. Raises ``ValueError`` on a bad entry."""
    from stonks.lab.catalog import strategy_catalog

    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    lists: dict[str, list[str]] = {
        name: list(body.get("tickers", []))
        for name, body in raw.items()
        if name != "idea" and isinstance(body, dict)
    }
    catalog = strategy_catalog()
    ideas: list[Idea] = []
    seen: set[str] = set()
    for entry in raw.get("idea", []):
        idea_id = str(entry.get("id", ""))
        if not idea_id or idea_id in seen:
            raise ValueError(f"idea id {idea_id!r} is missing or used twice")
        seen.add(idea_id)
        cls = catalog.get(str(entry.get("strategy", "")))
        if cls is None:
            raise ValueError(f"idea {idea_id}: unknown strategy {entry.get('strategy')!r}")
        tickers = list(entry.get("tickers", []))
        if "universe" in entry:
            if entry["universe"] not in lists:
                raise ValueError(f"idea {idea_id}: unknown list {entry['universe']!r}")
            tickers = lists[entry["universe"]]
        universe_id = entry.get("universe_id")
        if bool(tickers) == bool(universe_id):
            raise ValueError(f"idea {idea_id}: give tickers, universe or universe_id, one only")
        card = strategy_metadata(cls)
        ideas.append(
            Idea(
                id=idea_id,
                title=str(entry["title"]),
                strategy=str(entry["strategy"]),
                hypothesis=str(entry.get("hypothesis") or card.hypothesis),
                family=card.alpha_family,
                source=str(entry["source"]),
                fails_in=str(entry["fails_in"]),
                params=dict(entry.get("params", {})),
                tickers=tuple(tickers),
                universe_id=universe_id,
            )
        )
    return tuple(ideas)
