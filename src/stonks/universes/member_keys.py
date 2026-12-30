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
from typing import TYPE_CHECKING, Any, cast

import pandas as pd

from stonks.core.interval import Interval
from stonks.logging import get_logger
from stonks.store.bar_series import stored_series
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
    """Before ``effective`` (from ``valid_from``, or always when it is
    ``None``) the company traded as ``old``; its history now sits under
    ``new``."""

    old: str
    new: str
    effective: date
    valid_from: date | None = None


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
    """The curated changes shipped with Stonks
    (:mod:`stonks.universes.symbol_changes`)."""

    def __init__(self) -> None:
        super().__init__(SymbolChange(o, n, d) for o, n, d in US_SYMBOL_CHANGES)


def stored_symbol_changes(lake: Any) -> list[SymbolChange]:
    """The changes in the lake's ``symbol_changes`` table (migration 028):
    vendor rows and rows an operator added. Empty for a lake without it."""
    reader = getattr(lake, "get_symbol_changes", None)
    if not callable(reader):
        return []
    frame = cast(pd.DataFrame, reader())
    out: list[SymbolChange] = []
    row: Any
    for row in frame.itertuples(index=False):
        start = row.valid_from
        out.append(
            SymbolChange(
                str(row.old_symbol),
                str(row.new_symbol),
                _as_date(row.valid_to),
                None if start is None or pd.isna(start) else _as_date(start),
            )
        )
    return out


def _as_date(value: Any) -> date:
    return value if type(value) is date else cast(date, pd.Timestamp(value).date())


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


#: :func:`family` in SQL, over the column put in the braces.
_FAMILY_SQL = r"lower(regexp_replace({}, '(?i)_old[0-9]*(\.[^.]*)?$', '\1'))"


def _is_old(ticker: str) -> bool:
    return bool(_OLD.search(ticker.rpartition(".")[0] or ticker))


class LakeMemberKeyResolver(MemberKeyResolver):
    """Resolves keys against what the lake stores: daily bar series and
    ``instruments`` ids. The symbol changes are those of the source plus
    the lake's ``symbol_changes`` rows. See the module doc."""

    def __init__(self, changes: SymbolChangeSource | None = None) -> None:
        self._changes = changes or BundledSymbolChanges()

    def resolve(
        self, lake: DuckDBLake, spans: Sequence[MembershipSpan], as_of: date
    ) -> ResolvedMembers:
        out = ResolvedMembers(spans=[])
        resolved: list[tuple[MembershipSpan, bool]] = []
        for origin, span, key, warning in self._keys(lake, spans, as_of):
            if warning:
                out.warnings.append(warning)
            if key != origin:
                out.renamed[origin] = key
            resolved.append((MembershipSpan(key, span.start_date, span.end_date), key != origin))
        out.spans = _merge(resolved)
        if out.renamed:
            _log.info("universe.member_keys.resolved", renamed=len(out.renamed))
        return out

    def keys_at(
        self, lake: DuckDBLake, pairs: Sequence[tuple[str, date]], as_of: date
    ) -> list[str]:
        """The stored key of what each ``(ticker, day)`` named on that day. A
        one-day span never splits, so the answers line up with ``pairs``."""
        spans = [MembershipSpan(t, day, day + timedelta(days=1)) for t, day in pairs]
        return [key for _, _, key, _ in self._keys(lake, spans, as_of)]

    def _keys(
        self, lake: DuckDBLake, spans: Sequence[MembershipSpan], as_of: date
    ) -> list[tuple[str, MembershipSpan, str, str | None]]:
        """``(given ticker, part of its span, stored key, warning)`` in order,
        a span split at its symbol changes."""
        by_old: dict[str, list[SymbolChange]] = {}
        for change in [*self._changes.changes(), *stored_symbol_changes(lake)]:
            by_old.setdefault(change.old.casefold(), []).append(change)
        for changes in by_old.values():
            changes.sort(key=lambda c: c.effective)
        split = [
            (span.ticker, part) for span in spans for part in _apply_changes(span, by_old, 0, None)
        ]
        families = _stored_families(lake, {family(p.ticker) for _, p in split})
        candidates = {
            p.ticker: _candidates(p.ticker, families.get(family(p.ticker), [])) for _, p in split
        }
        coverage = daily_coverage(
            lake, sorted({c for cs in candidates.values() for c in cs}), as_of
        )
        # a lake that lists no instrument yet cannot tell an unknown symbol apart
        listed = bool(families) or _lists_instruments(lake)
        return [
            (origin, span, *_pick(span, candidates[span.ticker], coverage, as_of, listed=listed))
            for origin, span in split
        ]


def _apply_changes(
    span: MembershipSpan,
    by_old: dict[str, list[SymbolChange]],
    hops: int,
    after: date | None,
) -> list[MembershipSpan]:
    """``span`` split at the first symbol change of its key inside it: the
    part of the change's window in the span reads the new key (following
    that key's own later changes), the rest keeps the key. ``after``: only
    changes effective after it count (a chain follows the new key's
    *later* renames; on the change day itself the new key's own change
    concerns another company, see Under Armour's UA and UA-C)."""
    floor = span.start_date if after is None else max(span.start_date, after)
    change = next(
        (
            c
            for c in by_old.get(span.ticker.casefold(), [])
            if c.effective > floor
            and (c.valid_from is None or span.end_date is None or c.valid_from < span.end_date)
        ),
        None,
    )
    if change is None or hops >= _MAX_HOPS:
        return [span]
    end = span.end_date
    begin = span.start_date
    parts: list[MembershipSpan] = []
    if change.valid_from is not None and change.valid_from > begin:
        parts.append(MembershipSpan(span.ticker, begin, change.valid_from))
        begin = change.valid_from
    crosses = end is None or change.effective < end
    cut = change.effective if crosses else end
    parts += _apply_changes(
        MembershipSpan(change.new, begin, cut), by_old, hops + 1, change.effective
    )
    if crosses:
        parts += _apply_changes(
            MembershipSpan(span.ticker, change.effective, end), by_old, hops + 1, None
        )
    return parts


def _stored_families(lake: DuckDBLake, families: set[str]) -> dict[str, list[str]]:
    """``{family: stored keys}``: daily bar series first, then instrument
    ids, each key once."""
    out: dict[str, list[str]] = {}
    if not families:
        return out
    keys = stored_series(lake, Interval.DAY_1.code, families, fold_sql=_FAMILY_SQL.format("ticker"))
    rows = lake.con.execute(
        f"SELECT id FROM instruments WHERE {_FAMILY_SQL.format('id')} = ANY(?) ORDER BY id",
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


def daily_coverage(lake: DuckDBLake, keys: list[str], as_of: date) -> dict[str, tuple[date, date]]:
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


def _merge(spans: list[tuple[MembershipSpan, bool]]) -> list[MembershipSpan]:
    """Spans of one key that overlap or touch, joined when one of them was
    renamed (the flag): the parts of a renamed history and the key's own
    spans become one. Two spans the index lists under the key itself stay
    apart, so a reused symbol's spans (old Fox, new Fox) are judged
    alone."""
    out: list[MembershipSpan] = []
    by_key: dict[str, list[tuple[MembershipSpan, bool]]] = {}
    for span, renamed in spans:
        by_key.setdefault(span.ticker, []).append((span, renamed))
    for key, group in by_key.items():
        group.sort(key=lambda sr: sr[0].start_date)
        first, renamed = group[0]
        start, end = first.start_date, first.end_date
        for span, span_renamed in group[1:]:
            if (renamed or span_renamed) and (end is None or span.start_date <= end):
                end = None if end is None or span.end_date is None else max(end, span.end_date)
                renamed = True
                continue
            out.append(MembershipSpan(key, start, end))
            start, end, renamed = span.start_date, span.end_date, span_renamed
        out.append(MembershipSpan(key, start, end))
    return out
