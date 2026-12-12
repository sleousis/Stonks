"""Registries of universe providers and index sources.

Every concrete :class:`~stonks.universes.base.UniverseProvider` subclass in
a :mod:`stonks.universes.providers` module is a provider, keyed by its
``kind``. Every concrete
:class:`~stonks.universes.index_sources.base.IndexSource` subclass in a
:mod:`stonks.universes.index_sources` module is an index source, keyed by
its ``source_id``. Adding one is one new module; no list is edited.
Modules starting with ``_`` and ``base`` are skipped.
"""

from __future__ import annotations

from functools import cache
from typing import Any

from stonks.core.discovery import discover_classes, discover_instances
from stonks.universes.base import UniverseProvider


@cache
def _providers() -> dict[str, UniverseProvider]:
    from stonks.universes import providers

    return discover_instances(providers, UniverseProvider, "kind", what="universe kind")


def provider_kinds() -> list[str]:
    return sorted(_providers())


def provider_for(kind: str) -> UniverseProvider:
    try:
        return _providers()[kind]
    except KeyError:
        raise KeyError(
            f"unknown universe kind {kind!r}; choose one of {provider_kinds()}"
        ) from None


@cache
def _index_source_classes() -> dict[str, type]:
    from stonks.universes import index_sources
    from stonks.universes.index_sources.base import IndexSource

    return discover_classes(index_sources, IndexSource, "source_id", what="index source")


def index_source_ids() -> list[str]:
    return sorted(_index_source_classes())


def build_index_source(source_id: str, **kwargs: Any) -> Any:
    """The index source ``source_id`` (``KeyError`` when unknown)."""
    try:
        cls = _index_source_classes()[source_id]
    except KeyError:
        raise KeyError(
            f"unknown index source {source_id!r}; choose one of {index_source_ids()}"
        ) from None
    return cls(**kwargs)


def index_source_classes() -> dict[str, type]:
    """Every index source class by ``source_id``."""
    return dict(_index_source_classes())
