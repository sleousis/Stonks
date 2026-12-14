"""Deprecated routes and request fields: the one table (REQ-API-CONTRACT-6).

A deprecated route is marked ``deprecated=True`` on its decorator, and a
deprecated request field ``deprecated`` in its schema, so the contract says
so. Each one also has a row here with the day it was deprecated, its sunset
and the first release that may drop it. The API adds the ``Deprecation``
(RFC 9745) and ``Sunset`` (RFC 8594) headers from these rows
(``stonks.api.deprecation``): on every answer of a deprecated route, and on
an answer to a request that sent a deprecated field.

The rule: a deprecated route or field stays for at least one minor release,
so ``remove_in`` is at least the minor release after ``since_version``. A
test checks every row and that the rows match the contract.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date
from typing import Any

from pydantic import BaseModel, model_validator


@dataclass(frozen=True)
class Deprecation:
    """When something was deprecated and when it may go."""

    #: The day it was deprecated.
    since: date
    #: The release that first shipped it deprecated.
    since_version: str
    #: The first release that may remove it: at least the next minor release.
    remove_in: str
    #: The day after which it may stop answering.
    sunset: date
    #: What to use instead (a path or a field name).
    successor: str


#: Deprecated routes by ``operation_id``.
DEPRECATED_OPERATIONS: dict[str, Deprecation] = {
    "sendAssistantMessageLegacy": Deprecation(
        since=date(2026, 12, 6),
        since_version="1.0.0",
        remove_in="1.1.0",
        sunset=date(2027, 6, 30),
        successor="/api/assistant/conversations/{conversation_id}/messages",
    ),
    "decideAssistantAction": Deprecation(
        since=date(2026, 12, 6),
        since_version="1.0.0",
        remove_in="1.1.0",
        sunset=date(2027, 6, 30),
        successor="/api/assistant/turns/{turn_id}/resume",
    ),
}

#: Deprecated request fields by name.
DEPRECATED_FIELDS: dict[str, Deprecation] = {
    "flatten": Deprecation(
        since=date(2026, 9, 27),
        since_version="1.0.0",
        remove_in="1.1.0",
        sunset=date(2027, 6, 30),
        successor="buys_only",
    ),
    **{
        name: Deprecation(
            since=date(2026, 10, 12),
            since_version="1.0.0",
            remove_in="1.1.0",
            sunset=date(2027, 6, 30),
            successor=f"tuner_options.{name}",
        )
        for name in ("grid_size", "sampler", "prune")
    },
}

#: The deprecated fields one request sent; the API's middleware sets a list
#: here per request and reads it when the answer starts.
_SENT: ContextVar[list[str] | None] = ContextVar("deprecated_fields_sent", default=None)


def start_request() -> Any:
    """Start collecting the deprecated fields of one request; returns the
    token for :func:`end_request`."""
    return _SENT.set([])


def sent_fields() -> list[str]:
    """The deprecated fields the current request sent."""
    return list(_SENT.get() or [])


def end_request(token: Any) -> None:
    _SENT.reset(token)


def is_deprecated_field(info: Any) -> bool:
    """Whether a pydantic field is marked deprecated in its schema."""
    extra = info.json_schema_extra
    return bool(info.deprecated) or (isinstance(extra, dict) and bool(extra.get("deprecated")))


class NotesDeprecatedFields(BaseModel):
    """A request body that notes which deprecated fields a caller sent, so
    the answer carries the deprecation headers."""

    @model_validator(mode="after")
    def _note_deprecated(self) -> Any:
        sent = _SENT.get()
        if sent is not None:
            fields = type(self).model_fields
            sent.extend(
                name
                for name in sorted(self.model_fields_set)
                if name in fields and is_deprecated_field(fields[name])
            )
        return self
