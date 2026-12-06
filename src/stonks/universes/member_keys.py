"""Point-in-time member keys: which stored series a universe member reads.

An index history names each member by the symbol it traded under at the
time. The lake stores bars under the vendor's key of today, so three
things can differ:

- **Case.** EODHD index histories upper-case delisted names
  (``CSRA_OLD.US``) while its symbol lists and the backfill store
  ``CSRA_old.US``. The member resolves to the stored spelling.
- **Renames.** A renamed company's whole history sits under its new
  symbol (``RE.US`` is now ``EG.US``). A :class:`SymbolChangeSource`
  lists the changes; the part of a member window before the change reads
  the new key, the part after keeps the old symbol, which may name a
  later company by then.
- **Reused symbols.** When a symbol is freed and reused, the vendor moves
  the old company's history to ``<symbol>_old`` (``_old1``, ...). Among
  the stored series of a member's symbol family, the one whose bars
  cover the member window is picked.

When no stored series covers a member window a warning says so; the key
is kept as it is, so a later fetch can still fill it.

:class:`MemberKeyResolver` is the seam, :class:`LakeMemberKeyResolver` the
default; the refresh (:mod:`stonks.universes.refresh`) runs it for the
kinds whose provider sets ``resolves_member_keys``.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

import pandas as pd

from stonks.core.interval import Interval
from stonks.logging import get_logger
from stonks.universes.base import MembershipSpan
from stonks.universes.symbol_changes import US_SYMBOL_CHANGES

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.universes.member_keys")

#: ``CSRA_old`` / ``INFO_old1``: the vendor's key for a freed symbol's old history.
_OLD = re.compile(r"_old\d*$", re.IGNORECASE)
#: Longest chain of changes followed for one span (guards against a cycle).
_MAX_HOPS = 10
_EARLIEST = date(1900, 1, 1)


@dataclass(frozen=True)
class SymbolChange:
    """Before ``effective`` the company traded as ``old``; its history now
    sits under ``new``."""

    old: str
    new: str
    effective: date


class SymbolChangeSource(ABC):
    """Where ticker changes come from (a bundled list, later a vendor feed)."""

    @abstractmethod
    def changes(self) -> list[SymbolChange]:
        """Every known change."""


class StaticSymbolChanges(SymbolChangeSource):
    """A fixed list of changes."""

    def __init__(self, changes: Iterable[SymbolChange] = ()) -> None:
        self._changes = list(changes)

    def changes(self) -> list[SymbolChange]:
        return list(self._changes)


class BundledSymbolChanges(StaticSymbolChanges):
    """The changes shipped with Stonks (:mod:`stonks.universes.symbol_changes`)."""

    def __init__(self) -> None:
        super().__init__(SymbolChange(o, n, d) for o, n, d in US_SYMBOL_CHANGES)


@dataclass
class ResolvedMembers:
    spans: list[MembershipSpan]
    warnings: list[str] = field(default_factory=list)
    #: ``{member key: stored key}`` for every key that changed.
    renamed: dict[str, str] = field(default_factory=dict)


class MemberKeyResolver(ABC):
    """Maps membership spans to the stored keys they read."""

    @abstractmethod
    def resolve(
        self, lake: DuckDBLake, spans: Sequence[MembershipSpan], as_of: date
    ) -> ResolvedMembers:
        """``spans`` with each ticker replaced by its stored key over its
        window (a span may split at a symbol change), plus warnings. Reads
        only."""


def default_member_key_resolver() -> MemberKeyResolver:
    return LakeMemberKeyResolver(BundledSymbolChanges())


def family(ticker: str) -> str:
    """The symbol family of ``ticker``: lower case, without the ``_old``
    suffix (``CSRA_OLD.US`` and ``csra.us`` share ``csra.us``)."""
    symbol, dot, exchange = ticker.rpartition(".")
    if not dot:
        symbol, exchange = ticker, ""
    return (_OLD.sub("", symbol) + dot + exchange).lower()


def _is_old(ticker: str) -> bool:
    return bool(_OLD.search(ticker.rpartition(".")[0] or ticker))


class LakeMemberKeyResolver(MemberKeyResolver):
    """Resolves keys against what the lake stores: daily bar series and
    ``instruments`` ids. See the module doc."""

    def __init__(self, changes: SymbolChangeSource | None = None) -> None:
        self._changes = changes or BundledSymbolChanges()

    def resolve(
        self, lake: DuckDBLake, spans: Sequence[MembershipSpan], as_of: date
    ) -> ResolvedMembers:
        by_old: dict[str, list[SymbolChange]] = {}
        for change in self._changes.changes():
            by_old.setdefault(change.old.casefold(), []).append(change)
        for changes in by_old.values():
            changes.sort(key=lambda c: c.effective)
        split = [(span.ticker, part) for span in spans for part in _apply_changes(span, by_old, 0)]
        families = _stored_families(lake, {family(p.ticker) for _, p in split})
        candidates = {
            p.ticker: _candidates(p.ticker, families.get(family(p.ticker), [])) for _, p in split
        }
        coverage = _coverage(lake, sorted({c for cs in candidates.values() for c in cs}), as_of)
        # a lake that lists no instrument yet cannot tell an unknown symbol apart
        listed = bool(families) or _lists_instruments(lake)
        out = ResolvedMembers(spans=[])
        resolved: list[MembershipSpan] = []
        for origin, span in split:
            key, warning = _pick(span, candidates[span.ticker], coverage, as_of, listed=listed)
            if warning:
                out.warnings.append(warning)
            if key != origin:
                out.renamed[origin] = key
            resolved.append(MembershipSpan(key, span.start_date, span.end_date))
        out.spans = _merge(resolved)
        if out.renamed:
            _log.info("universe.member_keys.resolved", renamed=len(out.renamed))
        return out


def _apply_changes(
    span: MembershipSpan, by_old: dict[str, list[SymbolChange]], hops: int
) -> list[MembershipSpan]:
    """``span`` split at the first symbol change of its key inside it: the
    part before reads the new key (following that key's own changes), the
    part after keeps the key."""
    change = next(
        (c for c in by_old.get(span.ticker.casefold(), []) if c.effective > span.start_date),
        None,
    )
    if change is None or hops >= _MAX_HOPS:
        return [span]
    end = span.end_date
    crosses = end is None or change.effective < end
    cut = change.effective if crosses else end
    parts = _apply_changes(MembershipSpan(change.new, span.start_date, cut), by_old, hops + 1)
    if crosses:
        parts += _apply_changes(
            MembershipSpan(span.ticker, change.effective, end), by_old, hops + 1
        )
    return parts


def _stored_families(lake: DuckDBLake, families: set[str]) -> dict[str, list[str]]:
    """``{family: stored keys}``: daily bar series first, then instrument
    ids, each key once."""
    out: dict[str, list[str]] = {}
    if not families:
        return out
    store = getattr(lake, "bar_store", None)
    keys: list[str] = list(store.series_tickers(Interval.DAY_1)) if store is not None else []
    rows = lake.con.execute(
        r"""
        SELECT id FROM instruments
         WHERE lower(regexp_replace(id, '(?i)_old[0-9]*(\.[^.]*)?$', '\1')) = ANY(?)
         ORDER BY id
        """,
        [sorted(families)],
    ).fetchall()
    keys += [str(r[0]) for r in rows]
    for key in dict.fromkeys(keys):
        fam = family(key)
        if fam in families:
            out.setdefault(fam, []).append(key)
    return out


def _lists_instruments(lake: DuckDBLake) -> bool:
    return lake.con.execute("SELECT 1 FROM instruments LIMIT 1").fetchone() is not None


def _candidates(ticker: str, stored: list[str]) -> list[str]:
    """Stored keys ``ticker`` may read: its own spelling in any case first
    (the exact one before others), then, for a plain symbol, its ``_old``
    keys."""
    same = [k for k in stored if k.casefold() == ticker.casefold()]
    same.sort(key=lambda k: k != ticker)
    if _is_old(ticker):
        return same
    return same + [k for k in stored if _is_old(k)]


def _coverage(lake: DuckDBLake, keys: list[str], as_of: date) -> dict[str, tuple[date, date]]:
    """``{key: (first daily bar, last daily bar)}`` for keys with bars."""
    if not keys:
        return {}
    if getattr(lake, "bar_series_ready", lambda: False)():
        frame = lake.con.execute(
            "SELECT ticker, first_bar, last_bar FROM bar_series "
            "WHERE interval = ? AND ticker = ANY(?)",
            [Interval.DAY_1.code, keys],
        ).fetchdf()
    else:
        frame = lake.bar_coverage(keys, Interval.DAY_1, _EARLIEST, as_of)
    out: dict[str, tuple[date, date]] = {}
    for ticker, first_bar, last_bar in zip(
        frame["ticker"], frame["first_bar"], frame["last_bar"], strict=True
    ):
        first, last = _day(first_bar), _day(last_bar)
        if first is not None and last is not None:
            out[str(ticker)] = (first, last)
    return out


def _day(value: Any) -> date | None:
    if value is None or pd.isna(value):
        return None
    return date.fromisoformat(str(pd.Timestamp(value).date()))


def _overlap(window: tuple[date, date], bars: tuple[date, date]) -> int:
    return max(0, (min(window[1], bars[1]) - max(window[0], bars[0])).days + 1)


def _pick(
    span: MembershipSpan,
    candidates: list[str],
    coverage: dict[str, tuple[date, date]],
    as_of: date,
    *,
    listed: bool = True,
) -> tuple[str, str | None]:
    """The stored key ``span`` reads and a warning when none holds its
    history (for an unknown key only when the lake ``listed`` symbols)."""
    last_day = span.end_date - timedelta(days=1) if span.end_date else as_of
    window = (span.start_date, min(as_of, last_day))
    member = f"{span.ticker} (member {span.start_date} to {span.end_date or 'now'})"
    if not candidates:
        if not listed:
            return span.ticker, None
        return span.ticker, (
            f"{member}: the lake knows no series or instrument for it, so it reads no bars. "
            "Check the symbol: it may have been renamed (add a symbol change)."
        )
    scored = [(c, _overlap(window, coverage[c])) for c in candidates if c in coverage]
    best = max(scored, key=lambda cs: cs[1], default=None)
    if best is not None and best[1] > 0:
        return best[0], None
    own = [c for c in candidates if c.casefold() == span.ticker.casefold()]
    olds = [c for c in candidates if c not in own]
    key = own[0] if own else (olds[0] if len(olds) == 1 else span.ticker)
    if not scored:
        return key, None  # known, no bars yet: a fetch fills it
    held = ", ".join(f"{c} {coverage[c][0]} to {coverage[c][1]}" for c, _ in scored)
    return key, (
        f"{member}: no stored series holds its history for that window ({held}). "
        "The symbol was likely reused by a later company; add a symbol change if it was "
        "renamed."
    )


def _merge(spans: list[MembershipSpan]) -> list[MembershipSpan]:
    """Spans of one key that overlap or touch, joined."""
    out: list[MembershipSpan] = []
    by_key: dict[str, list[MembershipSpan]] = {}
    for span in spans:
        by_key.setdefault(span.ticker, []).append(span)
    for key, group in by_key.items():
        group.sort(key=lambda s: s.start_date)
        start, end = group[0].start_date, group[0].end_date
        for span in group[1:]:
            if end is None or span.start_date <= end:
                end = None if end is None or span.end_date is None else max(end, span.end_date)
                continue
            out.append(MembershipSpan(key, start, end))
            start, end = span.start_date, span.end_date
        out.append(MembershipSpan(key, start, end))
    return out
