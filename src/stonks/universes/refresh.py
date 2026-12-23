"""Refresh: materialise a stored universe into ``universe_membership``.

The provider of the definition's kind computes the spans (reads only).
Then one lake transaction writes any instrument rows or index history it
learned, replaces the universe's membership rows with the spans and
stamps the definition. Refreshing twice with the same inputs leaves the
same rows, so a scheduled refresh is safe to repeat.

A refresh that fails, or a process that dies in the middle, leaves the
members of the last good refresh whole. Either way the universe says so
until the next good one (``universe_refresh_failures``, REQ-UNIV-SET-25).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import TYPE_CHECKING

import pydantic

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.clock import today as utc_today
from stonks.ingest.pipeline import _rows_to_df
from stonks.ingest.redact import redact_secrets
from stonks.logging import get_logger
from stonks.universes.base import (
    IndexSourceFactory,
    RefreshContext,
    SourceFactory,
    StoredMembership,
    UniverseDefinition,
)
from stonks.universes.instruments import apply_symbol_changes
from stonks.universes.member_keys import MemberKeyResolver, default_member_key_resolver
from stonks.universes.membership_audit import MemberDiff
from stonks.universes.registry import build_index_source, provider_for
from stonks.universes.store import UniverseStore

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.universes.refresh")

#: Stored before a refresh starts, so it is what a killed process leaves.
STOPPED = "The refresh stopped before it finished."


def plain_refresh_error(exc: Exception) -> str:
    """Why a refresh failed, for the universe's page. A ``ValueError`` from
    a provider is already a sentence. Anything else is named by what it
    means, and the raw error stays in the log and the job."""
    from stonks.ingest.sources.base import DataSourceError, QuotaExceededError
    from stonks.universes.index_sources.base import IndexSourceError

    if isinstance(exc, pydantic.ValidationError):
        return "The definition has a mistake. Edit the universe and save it again."
    if isinstance(exc, QuotaExceededError):
        return "The data source's daily limit is used up. Try again tomorrow."
    unreachable = isinstance(exc, IndexSourceError) and exc.__cause__ is not None
    if unreachable or isinstance(exc, DataSourceError | OSError):
        return "The data source did not answer. Try again later."
    if isinstance(exc, ValueError | IndexSourceError) and str(exc).strip():
        return redact_secrets(str(exc))
    return "Something went wrong on our side. Try again, or ask an admin to read the log."


@dataclass
class RefreshResult:
    universe_id: str
    kind: str
    #: Distinct tickers with at least one span.
    members: int
    #: Tickers with an open span (members on the refresh date).
    current_members: int
    spans: int
    refreshed_at: datetime | None
    warnings: list[str] = field(default_factory=list)
    #: Members on the refresh date that were not before it, and the ones
    #: that left (REQ-DATA-UNI-10: the audit row lists both).
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)

    @property
    def diff(self) -> MemberDiff:
        return MemberDiff(added=tuple(self.added), removed=tuple(self.removed))


def refresh_universe(
    lake: DuckDBLake,
    universe_id: str,
    *,
    as_of: date | None = None,
    source_factory: SourceFactory | None = None,
    index_source_factory: IndexSourceFactory | None = None,
    member_keys: MemberKeyResolver | None = None,
    allowed: Callable[[UniverseDefinition], None] | None = None,
) -> RefreshResult:
    """Materialise ``universe_id`` (``KeyError`` when unknown,
    ``ValueError`` when its provider cannot). ``source_factory`` builds a
    data source by id for exchange universes; ``index_source_factory``
    builds an index adapter by id (default: the index source registry).
    ``member_keys`` maps the spans of kinds with ``resolves_member_keys``
    to the keys the lake stores (default: the lake and the bundled symbol
    changes). ``allowed`` may refuse the refresh by raising (the app checks
    the owner may still read the universe a rule starts from). A failure is
    recorded on the universe, then raised."""
    store = UniverseStore(lake)
    definition = store.get(universe_id)
    store.mark_refresh_failed(universe_id, STOPPED)
    try:
        if allowed is not None:
            allowed(definition)
        return _refresh(
            lake,
            store,
            definition,
            as_of=as_of or utc_today(SYSTEM_CLOCK),
            source_factory=source_factory,
            index_source_factory=index_source_factory,
            member_keys=member_keys,
        )
    except Exception as exc:
        try:
            store.mark_refresh_failed(universe_id, plain_refresh_error(exc))
        except Exception as again:  # the row from the start still says it stopped
            _log.warning("universe.refresh.mark_failed", error=type(again).__name__)
        _log.warning(
            "universe.refresh.failed", universe_id=universe_id, error_type=type(exc).__name__
        )
        raise


def _refresh(
    lake: DuckDBLake,
    store: UniverseStore,
    definition: UniverseDefinition,
    *,
    as_of: date,
    source_factory: SourceFactory | None,
    index_source_factory: IndexSourceFactory | None,
    member_keys: MemberKeyResolver | None,
) -> RefreshResult:
    universe_id = definition.id
    provider = provider_for(definition.kind)
    spec = provider.parse_spec(definition.spec)
    through = store.rebalanced_through(universe_id)
    previous = (
        StoredMembership(tuple(store.membership(universe_id)), through)
        if through is not None and through <= as_of
        else None
    )
    ctx = RefreshContext(
        lake=lake,
        as_of=as_of,
        source=source_factory,
        index_source=index_source_factory or build_index_source,
        previous=previous,
    )
    out = provider.materialize(spec, ctx)
    if provider.resolves_member_keys and out.spans:
        resolver = member_keys or default_member_key_resolver()
        resolved = resolver.resolve(lake, out.spans, ctx.as_of)
        out.spans = resolved.spans
        out.warnings.extend(resolved.warnings)
    with lake.transaction():
        before = lake.members_as_of(universe_id, ctx.as_of)
        if out.profiles:
            lake.upsert_instrument_profile(_rows_to_df(out.profiles))
        if out.index_history is not None:
            store.save_index_history(out.index_history)
        n_spans = store.replace_membership(universe_id, out.spans)
        apply_symbol_changes(lake)  # ids follow a change whose day came
        tickers = {s.ticker for s in out.spans}
        current = {s.ticker for s in out.spans if s.end_date is None or s.end_date > ctx.as_of}
        store.set_rebalanced_through(universe_id, out.rebalanced_through)
        store.mark_refreshed(universe_id, len(tickers))
        diff = MemberDiff.between(before, lake.members_as_of(universe_id, ctx.as_of))
    for warning in out.warnings:
        _log.warning("universe.refresh.warning", universe_id=universe_id, warning=warning)
    _log.info(
        "universe.refreshed",
        universe_id=universe_id,
        kind=definition.kind,
        members=len(tickers),
        spans=n_spans,
    )
    return RefreshResult(
        universe_id=universe_id,
        kind=definition.kind,
        members=len(tickers),
        current_members=len(current),
        spans=n_spans,
        refreshed_at=store.get(universe_id).refreshed_at,
        warnings=list(out.warnings),
        added=list(diff.added),
        removed=list(diff.removed),
    )
