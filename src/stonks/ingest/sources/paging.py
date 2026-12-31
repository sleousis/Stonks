"""One rule for reading a paged vendor endpoint to its end
(:func:`read_pages`), so no list ends early and none goes on for ever."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from stonks.ingest.sources.base import DataSourceError

#: Pages one list may have: a guard against a vendor that never stops.
MAX_PAGES = 500


class PagingError(DataSourceError):
    """A paged list stopped with rows left, so what was read is not all of it."""


class PageLimitError(PagingError):
    """The list has more pages than may be read."""


@dataclass(frozen=True)
class Page[T]:
    """One answer of a paged endpoint."""

    rows: Sequence[T]
    #: The rows as the vendor sent them, unreadable ones too.
    items: Sequence[Any]
    #: Whether the vendor says there is another page (``None``: it does not say).
    more: bool | None = None


def read_pages[T](
    fetch: Callable[[int], Page[T]],
    *,
    what: str,
    limit: int | None = None,
    max_pages: int = MAX_PAGES,
) -> Iterator[T]:
    """Every row of ``what``. ``fetch(offset)`` reads the page that starts
    at row ``offset``.

    An empty page ends the list, and so does a page the vendor calls the
    last. When it does not say, a page shorter than ``limit`` is the last.
    A page that repeats the one before it, or more than ``max_pages`` pages,
    raises: the rest was not read."""
    offset = 0
    previous: Sequence[Any] | None = None
    for _ in range(max_pages):
        page = fetch(offset)
        if not page.items:
            return
        if page.items == previous:
            raise PagingError(f"{what}: the page at row {offset} repeats the one before it")
        yield from page.rows
        more = page.more
        if more is None:
            more = limit is not None and len(page.items) >= limit
        if not more:
            return
        offset += len(page.items)
        previous = page.items
    raise PageLimitError(
        f"{what}: there are more than {max_pages} pages, and the rest was not read"
    )
