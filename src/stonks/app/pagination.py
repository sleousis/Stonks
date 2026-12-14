"""Pagination shared by every list operation.

Every record list answers a :class:`Page` and takes ``limit`` and
``offset``. Lists that grow fast while someone reads them (orders, fills,
the audit log, jobs, lab runs) answer a :class:`CursorPage` too: its
``next_cursor`` names the last row of the page, and asking with
``cursor=...`` continues right after it, so rows added at the top never
shift the next page (REQ-API-LIST-3). The cursor is opaque to clients.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Sequence
from typing import Any, Protocol

from pydantic import BaseModel, Field

from stonks.app.errors import ValidationError

#: The longest cursor a request may carry: a few sort keys, base64 JSON.
CURSOR_MAX_LENGTH = 512


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


class CursorPage[T](Page[T]):
    """A :class:`Page` that can also be read with a cursor."""

    next_cursor: str | None = Field(
        default=None,
        description="Pass as `cursor` to read the rows after this page; "
        "null on the last page. Rows added meanwhile never shift it.",
    )


class PageWindow(Protocol):
    """What :func:`page_of` needs from a request: ``api.deps.PageParams``."""

    @property
    def limit(self) -> int: ...

    @property
    def offset(self) -> int: ...


def page_of[T](items: Sequence[T], window: PageWindow) -> Page[T]:
    """One page of a list already read in full: for small per-user lists
    (tokens, halts, portfolios, ...) where a SQL ``LIMIT`` buys nothing.
    ``total`` counts the whole list."""
    start = window.offset
    return Page[T](
        items=list(items[start : start + window.limit]),
        total=len(items),
        limit=window.limit,
        offset=window.offset,
    )


def encode_cursor(values: Sequence[Any]) -> str:
    """The opaque cursor for a row's sort key."""
    raw = json.dumps(list(values), separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def decode_cursor(token: str, width: int) -> list[Any]:
    """The sort key in a cursor; a cursor that is not one of ours is a 422."""
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        values = json.loads(raw)
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise ValidationError("cursor is not valid: pass a next_cursor as it came") from None
    if (
        not isinstance(values, list)
        or len(values) != width
        or not all(isinstance(v, str | int | float) and not isinstance(v, bool) for v in values)
    ):
        raise ValidationError("cursor is not valid: pass a next_cursor as it came")
    return values


class Keyset:
    """A stable newest-first order over SQL columns that ends in a unique
    key, and the ``WHERE`` part that continues after a cursor.

    ``columns`` are code-defined SQL expressions, never request input.
    Their values must not be NULL.
    """

    def __init__(self, *columns: str) -> None:
        if not columns:
            raise ValueError("a keyset needs at least one column")
        self.columns = columns

    @property
    def order_by(self) -> str:
        return ", ".join(f"{c} DESC" for c in self.columns)

    def after(self, cursor: str | None) -> tuple[str, list[Any]]:
        """``(c1, c2) < (?, ?)`` for the rows after ``cursor``, or nothing."""
        if cursor is None:
            return "", []
        values = decode_cursor(cursor, len(self.columns))
        marks = ", ".join("?" for _ in self.columns)
        return f"({', '.join(self.columns)}) < ({marks})", values

    def next_cursor(self, rows: Sequence[Any], keys: Sequence[str], limit: int) -> str | None:
        """The cursor after the last of ``limit`` rows when the query read
        ``limit + 1`` (one more row means there is a next page)."""
        if len(rows) <= limit:
            return None
        last = rows[limit - 1]
        return encode_cursor([last[k] for k in keys])


def and_where(clause: str, extra: str) -> str:
    """``clause`` (a ``WHERE ...`` or nothing) with one more condition."""
    if not extra:
        return clause
    return f"{clause} AND {extra}" if clause.strip() else f" WHERE {extra}"
