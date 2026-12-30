"""Who uses a stored universe: the daily trading run, the market breadth
card, registered strategies, rule universes and screen alerts.

Two rules need the answer:

- a universe in use is never deleted (REQ-UNIV-SET-24). The tick would
  trade nothing, and a lab result could no longer be checked again;
- a universe named by an active strategy or an enabled subscription is
  readable by every signed-in person (REQ-UNIV-SET-23), since they can
  follow what it feeds.

A strategy names a universe in its rules (Choose from a stored list,
:mod:`stonks.production.own_lists`) or through its lab run: the artifact's
``meta.json`` holds the manifest, and a retrain fits it on that universe
again (:mod:`stonks.lifecycle.retrain`).
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from stonks.logging import get_logger
from stonks.universes.store import UniverseStore

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

_log = get_logger("stonks.universes.usage")

UseKind = Literal["production", "breadth", "strategy", "universe", "screen_alert"]


@dataclass(frozen=True)
class UniverseUse:
    """One thing that names a universe. ``owner_id`` is set where the thing
    is private to a person (a screen alert)."""

    kind: UseKind
    id: str
    name: str | None = None
    #: A strategy's status (``active``, ``shadow``, ``retired``).
    status: str | None = None
    owner_id: str | None = None


def universe_uses(
    universe_id: str, *, lake: DuckDBLake, state: SqliteState, settings: Any
) -> list[UniverseUse]:
    """Everything that names ``universe_id``, the trading run first."""
    uses: list[UniverseUse] = []
    if settings.production.universe == universe_id:
        uses.append(UniverseUse("production", "production.universe"))
    if settings.breadth.universe_id == universe_id:
        uses.append(UniverseUse("breadth", "breadth.universe_id"))
    for sid, (status, named) in strategy_universes(state, settings.registry.artifacts_dir).items():
        if named == universe_id:
            uses.append(UniverseUse("strategy", sid, status=status))
    for definition in UniverseStore(lake).list():
        if definition.id != universe_id and definition.spec.get("universe_id") == universe_id:
            uses.append(UniverseUse("universe", definition.id, name=definition.name))
    rows = state.sql(
        "SELECT s.id, s.name, s.owner_id, s.spec_json FROM screen_alerts a"
        " JOIN screens s ON s.id = a.screen_id ORDER BY a.created_at, s.id"
    )
    for row in rows:
        if _loads(row["spec_json"]).get("universe_id") == universe_id:
            uses.append(
                UniverseUse("screen_alert", row["id"], name=row["name"], owner_id=row["owner_id"])
            )
    return uses


def strategy_universes(state: SqliteState, artifacts_dir: Any) -> dict[str, tuple[str, str]]:
    """``{strategy_id: (status, universe_id)}`` for every registered
    strategy that chooses from a stored universe, or whose lab run was on
    one."""
    from stonks.production.own_lists import own_universe
    from stonks.registry.store import StrategyRegistry

    registry = StrategyRegistry(state=state, artifacts_dir=Path(artifacts_dir))
    found: dict[str, tuple[str, str]] = {}
    for handle in registry.list_all():
        named = own_universe(handle.class_path, handle.params) or _named_in(
            handle.artifact_path / "meta.json"
        )
        if named is not None:
            found[handle.id] = (handle.status, named)
    return found


def open_universes(state: SqliteState, artifacts_dir: Any) -> set[str]:
    """The universes an active strategy or an enabled subscription names:
    readable by everyone who signs in.

    A strategy made of rules carries whatever id its author typed, so its
    list only opens when the list's owner said yes to that as they put the
    strategy on trial (:func:`confirmed_lists`, REQ-FLOW-SAFE-4)."""
    named = confirmed_lists(state, strategy_universes(state, artifacts_dir))
    if not named:
        return set()
    followed = {
        r["strategy_id"]
        for r in state.sql("SELECT DISTINCT strategy_id FROM subscriptions WHERE enabled = 1")
    }
    return {u for sid, (status, u) in named.items() if status == "active" or sid in followed}


def confirmed_lists(
    state: SqliteState, named: dict[str, tuple[str, str]]
) -> dict[str, tuple[str, str]]:
    """``named`` without the lists of rule strategies nobody may open: a yes
    counts when it came from the person who owns the list now."""
    from stonks.production.own_lists import own_universe
    from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH

    if not named:
        return named
    rules = {
        str(r["id"])
        for r in state.sql("SELECT id, class_path, params_json FROM strategies")
        if r["id"] in named
        and (
            r["class_path"] == RULE_STRATEGY_CLASS_PATH
            or own_universe(r["class_path"], _loads(r["params_json"] or "{}")) is not None
        )
    }
    owners = {
        str(r["universe_id"]): r["owner_id"]
        for r in state.sql("SELECT universe_id, owner_id FROM universe_access")
    }
    said = {
        (str(r["strategy_id"]), str(r["universe_id"])): r["opened_by"]
        for r in state.sql("SELECT strategy_id, universe_id, opened_by FROM strategy_list_opens")
    }

    def opens(sid: str, universe: str) -> bool:
        if sid not in rules or (sid, "*") in said:
            return True
        by = said.get((sid, universe))
        return by is not None and by == owners.get(universe)

    return {sid: found for sid, found in named.items() if opens(sid, found[1])}


def describe_uses(uses: Iterable[UniverseUse], viewer_id: str | None = None) -> list[str]:
    """Each use in plain words. Another person's screen alert is counted
    and never named: a saved screen is private, from admins too."""
    words: list[str] = []
    others = 0
    for use in uses:
        if use.kind == "production":
            words.append("the daily trading run")
        elif use.kind == "breadth":
            words.append("the market breadth card")
        elif use.kind == "strategy":
            words.append(f"strategy {use.id} ({_STATUS.get(use.status or '', use.status)})")
        elif use.kind == "universe":
            words.append(f"rule universe {use.id}")
        elif use.owner_id == viewer_id:
            words.append(f"your screen alert {use.name!r}")
        else:
            others += 1
    if others:
        words.append(
            "a screen alert of another person"
            if others == 1
            else f"{others} screen alerts of other people"
        )
    return words


_STATUS = {"active": "active", "shadow": "on trial", "retired": "retired"}


def _named_in(meta: Path) -> str | None:
    try:
        changed = meta.stat().st_mtime_ns
    except OSError:
        return None  # registered without an artifact
    return _read_named(str(meta), changed)


@lru_cache(maxsize=4096)
def _read_named(path: str, changed: int) -> str | None:
    """The artifact's universe id, read once per version of the file: in
    the lab run's manifest, or at the top of a retrained version's meta."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        _log.warning("universe.usage_unreadable", path=path, error=type(exc).__name__)
        return None
    meta = _loads(text)
    manifest = meta.get("manifest")
    dataset = manifest.get("dataset") if isinstance(manifest, dict) else None
    named = (dataset.get("universe_id") if isinstance(dataset, dict) else None) or meta.get(
        "universe_id"
    )
    return named if isinstance(named, str) and named else None


def _loads(text: str) -> dict[str, Any]:
    try:
        loaded = json.loads(text)
    except ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}
