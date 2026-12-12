"""The streaming source registry (roadmap 21.1).

A source is one module in :mod:`stonks.streaming.sources` whose class is
decorated with :func:`register_stream_source`. Adding one never edits a
list. :func:`build_stream_source` builds a registered source from settings.
"""

from __future__ import annotations

from collections.abc import Callable

from stonks.core.discovery import import_once, register_into
from stonks.streaming.base import StreamConfigError, StreamContext, StreamingSource

_SOURCES: dict[str, type[StreamingSource]] = {}


def register_stream_source[S: type[StreamingSource]](source_id: str) -> Callable[[S], S]:
    if not source_id or source_id != source_id.lower() or not source_id.isidentifier():
        raise ValueError(f"bad streaming source id {source_id!r}")

    def decorate(cls: S) -> S:
        register_into(_SOURCES, source_id, cls, what="streaming source")
        cls.source_id = source_id
        return cls

    return decorate


def _discover() -> None:
    import_once("stonks.streaming.sources", skip=())


def stream_source_classes() -> dict[str, type[StreamingSource]]:
    """Every registered streaming source, by id."""
    _discover()
    return dict(sorted(_SOURCES.items()))


def stream_source_class(source_id: str) -> type[StreamingSource]:
    cls = stream_source_classes().get(source_id)
    if cls is None:
        known = ", ".join(stream_source_classes())
        raise StreamConfigError(f"unknown streaming source {source_id!r} (known: {known})")
    return cls


def build_stream_source(ctx: StreamContext, source_id: str | None = None) -> StreamingSource:
    """The source ``source_id`` (default ``[streaming] source``), built from ``ctx``."""
    return stream_source_class(source_id or ctx.settings.streaming.source).from_settings(ctx)
