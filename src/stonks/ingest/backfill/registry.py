"""Backfill phases, discovered from :mod:`stonks.ingest.backfill.phases`.
A new phase is one new module there; no list is edited."""

from __future__ import annotations

from collections.abc import Collection
from functools import cache

from stonks.core.discovery import discover_instances
from stonks.ingest.backfill import phases as _package
from stonks.ingest.backfill.base import BackfillPhase


@cache
def _phases() -> dict[str, BackfillPhase]:
    return discover_instances(_package, BackfillPhase, "phase_id", skip=(), what="backfill phase")


def all_phases() -> list[BackfillPhase]:
    """Every phase, in the order they run."""
    return sorted(_phases().values(), key=lambda p: (p.order, p.phase_id))


def select_phases(ids: Collection[str] | None) -> list[BackfillPhase]:
    """The phases named in ``ids``, in run order. ``None`` or empty: every
    phase but those that run on request only."""
    phases = all_phases()
    if not ids:
        return [p for p in phases if not p.on_request]
    known = {p.phase_id for p in phases}
    unknown = sorted(set(ids) - known)
    if unknown:
        raise ValueError(f"unknown backfill phases {unknown}; known: {sorted(known)}")
    return [p for p in phases if p.phase_id in set(ids)]
