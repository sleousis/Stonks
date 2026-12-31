"""LibraryService: every strategy of this install and the built-in ideas,
listed by how far each one got (REQ-LEAD-LIB-1 to -9).

- An entry carries one evidence level (:mod:`stonks.production.evidence_level`)
  and the date it fell short of its test. It never carries a return, a ratio
  or an amount, and there is no order but the library's own: the level, then
  the days held up on paper, then the name.
- A strategy that was stopped stays listed, and one that cannot be read is
  marked and never hides the others.
- Strategies are ranked, never people. The author is ``you``, ``member``,
  ``stonks`` or ``unknown``, for an admin too. Nothing says who follows a
  strategy, in which portfolio, or with what money.
- ``copying`` says what a trader can do with it: copy its ``rules`` into a
  draft, try a ``built_in`` one in the lab, or nothing with ``private_code``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import date
from typing import Any, Literal, cast

from pydantic import BaseModel, Field

from stonks.app.context import AppContext
from stonks.app.leaderboard import install_track_record, twin_candidate
from stonks.app.newer_versions import newest_versions
from stonks.app.strategy_access import author_ids
from stonks.app.strategy_evidence import EvidenceReader, built_strategy
from stonks.app.strategy_names import strategy_names
from stonks.app.strategy_twins import StrategyTwin, find_twins
from stonks.app.track_record import TrackRecord
from stonks.auth.principal import Principal
from stonks.core.types import AssetClass
from stonks.ideas import builtin_ideas, load_results
from stonks.ideas.catalog import Idea
from stonks.ideas.results import IdeaResult, held_up
from stonks.logging import get_logger
from stonks.production.evidence_level import (
    LEVEL_WORDS,
    LEVELS,
    EvidenceKey,
    EvidenceLevel,
)
from stonks.registry.provenance import USER_CODE_NAMESPACE, is_source
from stonks.registry.store import StrategyHandle
from stonks.strategies.base import AlphaFamily, TradingRhythm, strategy_metadata
from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH
from stonks.strategies.rules.meaning import rule_inside
from stonks.strategies.trading_rhythm import trading_rhythm
from stonks.strategies.words import plain_title, strategy_words

__all__ = [
    "Copying",
    "LibraryAuthor",
    "LibraryEntry",
    "LibraryLevel",
    "LibraryService",
    "LibraryView",
]

_log = get_logger("stonks.app.library")

LibraryAuthor = Literal["you", "member", "stonks", "unknown"]
Copying = Literal["rules", "built_in", "private_code"]
#: Tickers an entry lists. A longer list is counted.
_MAX_TICKERS = 12


class LibraryEntry(BaseModel):
    #: The strategy's id, or the idea's.
    id: str
    kind: Literal["strategy", "idea"]
    name: str
    #: What it does, in one plain line.
    summary: str = ""
    #: The reason it should work, written down before it was tested.
    idea: str = ""
    family: AlphaFamily = "other"
    asset_classes: list[AssetClass] = Field(default_factory=list[AssetClass])
    rhythm: TradingRhythm | None = Field(
        default=None, description="How often it decides. Null when its code is private."
    )
    #: The names its rules are fixed to, at most 12. Empty when it picks from
    #: a universe.
    tickers: list[str] = Field(default_factory=list[str])
    n_tickers: int = 0
    author: LibraryAuthor
    #: active, shadow or retired. Null for an idea nobody put on trial.
    status: str | None = None
    level: EvidenceKey
    level_words: str
    #: Sessions on paper so far. 0 once it fell short of its test.
    days_on_paper: int = 0
    fell_short_on: date | None = Field(
        default=None,
        description="Set while its result reads below what its test suggested: since this day.",
    )
    #: Ids of the robustness tests it failed.
    failed_tests: list[str] = Field(default_factory=list[str])
    copying: Copying
    #: The catalog name and settings the lab takes for a built-in one.
    lab_strategy: str | None = None
    #: The entry earlier in the library that this one is almost the same as
    #: (REQ-LEAD-LIB-8). Null for an entry of its own.
    almost_same_as: StrategyTwin | None = None
    #: The newest version its author linked to it (REQ-LEAD-LIB-7), or null.
    newer_version: str | None = None
    #: It could not be read, so its level says nothing.
    unavailable: bool = False


class LibraryLevel(BaseModel):
    level: EvidenceKey
    words: str
    #: Entries of this level that pass the other filters.
    count: int


class LibraryView(BaseModel):
    """In library order, best evidence first."""

    entries: list[LibraryEntry]
    #: Every level, best first.
    levels: list[LibraryLevel]
    #: Entries before any filter.
    total: int
    #: How many strategies that finished their paper period did as well as
    #: their test suggested, stopped ones counted (REQ-LEAD-LIB-9).
    track_record: TrackRecord | None = None


class LibraryService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def library(
        self,
        *,
        q: str | None = None,
        family: AlphaFamily | None = None,
        asset_class: AssetClass | None = None,
        rhythm: TradingRhythm | None = None,
        author: LibraryAuthor | None = None,
        level: EvidenceKey | None = None,
        principal: Principal | None = None,
    ) -> LibraryView:
        strategies, record = self._strategies(principal)
        entries = [*strategies, *self._ideas()]
        total = len(entries)
        words = (q or "").casefold().split()
        keep: list[Callable[[LibraryEntry], bool]] = [
            lambda e: all(w in _text(e) for w in words),
            lambda e: family is None or e.family == family,
            lambda e: asset_class is None or asset_class in e.asset_classes,
            lambda e: rhythm is None or e.rhythm == rhythm,
            lambda e: author is None or e.author == author,
        ]
        entries = [e for e in entries if all(k(e) for k in keep)]
        counts = [
            LibraryLevel(
                level=key, words=LEVEL_WORDS[key], count=sum(e.level == key for e in entries)
            )
            for key in reversed(LEVELS)
        ]
        shown = [e for e in entries if level is None or e.level == level]
        return LibraryView(
            entries=sorted(shown, key=_order), levels=counts, total=total, track_record=record
        )

    # ---- strategies ----------------------------------------------------------

    def _strategies(
        self, principal: Principal | None
    ) -> tuple[list[LibraryEntry], TrackRecord | None]:
        with self._ctx.state() as state:
            registry = self._ctx.registry_on(state)
            handles = registry.list_all()
            ids = [h.id for h in handles]
            names, authors = strategy_names(state, ids), author_ids(state, ids)
            reader = EvidenceReader(state, registry, self._ctx.settings)
            entries = [
                _strategy_entry(h, names[h.id], _author(h, authors.get(h.id), principal), reader)
                for h in handles
            ]
            newest = newest_versions(state, ids)
            for entry in entries:
                entry.newer_version = newest.get(entry.id, (None,))[0]
            record = install_track_record(state, registry, handles, self._ctx.settings.golive)
        return _folded(entries, handles), record

    # ---- built-in ideas --------------------------------------------------------

    def _ideas(self) -> list[LibraryEntry]:
        try:
            ideas, results = builtin_ideas(), load_results()
        except Exception as exc:  # a broken file never hides the strategies
            _log.warning("library.ideas_failed", error=str(exc))
            return []
        return [_idea_entry(i, results.get(i.id)) for i in ideas]


def _folded(entries: list[LibraryEntry], handles: list[StrategyHandle]) -> list[LibraryEntry]:
    """``entries`` in library order, each one that is almost the same as an
    earlier one marked with it."""
    ordered = sorted(entries, key=_order)
    by_id = {h.id: h for h in handles}
    try:
        twins = find_twins([twin_candidate(by_id[e.id]) for e in ordered])
    except Exception as exc:  # folding never hides an entry
        _log.warning("library.twins_failed", error=type(exc).__name__)
        return ordered
    return [e.model_copy(update={"almost_same_as": twins.get(e.id)}) for e in ordered]


def _order(entry: LibraryEntry) -> tuple[int, int, str, str]:
    """REQ-LEAD-LIB-3. No return and no ratio, on purpose."""
    return (
        -LEVELS.index(entry.level),
        -entry.days_on_paper,
        entry.name.casefold(),
        entry.id,
    )


def _text(entry: LibraryEntry) -> str:
    """What a search looks through: the name, the tickers and the idea."""
    return " ".join([entry.name, entry.summary, entry.idea, *entry.tickers]).casefold()


def _author(
    handle: StrategyHandle, recorded: str | None, principal: Principal | None
) -> LibraryAuthor:
    if handle.created_by == "starter":
        return "stonks"
    person = recorded or (None if is_source(handle.created_by) else handle.created_by)
    if person is None:
        return "unknown"
    return "you" if principal is not None and person == principal.user_id else "member"


def _strategy_entry(
    handle: StrategyHandle, name: str, author: LibraryAuthor, reader: EvidenceReader
) -> LibraryEntry:
    strategy = built_strategy(handle.class_path, handle.params)
    private = handle.class_path.startswith(USER_CODE_NAMESPACE)
    copying: Copying = "private_code" if private else "built_in"
    if handle.class_path == RULE_STRATEGY_CLASS_PATH:
        copying = "rules"
    unavailable = False
    try:
        evidence = reader.read(handle, strategy)
    except Exception as exc:  # one broken strategy never hides the others
        _log.warning("library.strategy_failed", strategy_id=handle.id, error=type(exc).__name__)
        evidence, unavailable = EvidenceLevel("idea"), True
    entry = LibraryEntry(
        id=handle.id,
        kind="strategy",
        name=name,
        author=author,
        status=handle.status,
        level=evidence.level,
        level_words=evidence.words,
        days_on_paper=evidence.days_on_paper,
        fell_short_on=evidence.fell_short_on,
        failed_tests=list(evidence.failed_tests),
        copying=copying,
        unavailable=unavailable,
    )
    if strategy is None:
        return entry
    return entry.model_copy(update=_facts(strategy, private=private))


def _facts(strategy: Any, *, private: bool) -> dict[str, Any]:
    """What the strategy is, in the words its maker or its class gives."""
    meta = strategy_metadata(strategy)
    rule = rule_inside(strategy)
    spec = rule.spec if rule is not None else {}
    names = [] if private else _tickers(strategy, spec)
    title = plain_title(type(strategy))
    return {
        "summary": str(
            spec.get("description")
            or strategy_words(strategy)
            or getattr(type(strategy), "summary", "")
            or title
        ),
        "idea": str(spec.get("hypothesis") or meta.hypothesis or ""),
        "family": meta.alpha_family,
        "asset_classes": list(meta.applicable_asset_classes),
        "rhythm": trading_rhythm(strategy),
        "tickers": names[:_MAX_TICKERS],
        "n_tickers": len(names),
        "lab_strategy": None if private or rule is not None else _lab_name(strategy),
    }


def _tickers(strategy: Any, spec: dict[str, Any]) -> list[str]:
    fixed = getattr(strategy, "traded_tickers", None)
    found = cast("Iterable[str]", fixed()) if callable(fixed) else ()
    listed = (spec.get("universe") or {}).get("tickers") or ()
    return list(dict.fromkeys(str(t) for t in (*found, *listed) if t))


def _lab_name(strategy: Any) -> str | None:
    """The name the lab takes, ``None`` for one it does not offer alone."""
    from stonks.lab.catalog import is_wrapper, strategy_catalog

    cls = type(strategy)
    known = strategy_catalog().get(getattr(cls, "id", ""))
    return cls.id if known is cls and not is_wrapper(cls) else None


def _idea_entry(idea: Idea, result: IdeaResult | None) -> LibraryEntry:
    from stonks.lab.catalog import strategy_catalog

    level: EvidenceKey = "idea" if result is None else "robust" if held_up(result) else "tested"
    strategy = strategy_catalog()[idea.strategy](dict(idea.params))
    failed = (
        []
        if result is None
        else [t.test_id for t in result.tests if not t.passed and not t.not_needed]
    )
    facts = _facts(strategy, private=False)
    return LibraryEntry(
        **facts
        | {
            "idea": idea.hypothesis,
            "family": idea.family,
            "tickers": list(idea.tickers[:_MAX_TICKERS]),
            "n_tickers": len(idea.tickers),
            "lab_strategy": idea.strategy,
        },
        id=idea.id,
        kind="idea",
        name=idea.title,
        author="stonks",
        level=level,
        level_words=LEVEL_WORDS[level],
        failed_tests=failed,
        copying="built_in",
    )
