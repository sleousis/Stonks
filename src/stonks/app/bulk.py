"""The one answer shape for a route that acts on many items (REQ-API-ERR-10).

Such a route answers 200 with ``ok`` (the items that worked, each in the
route's own view) and ``failed`` (one :class:`BulkFailure` per item that did
not, with a plain reason). One item failing never fails the others, and the
route never answers 500 for it. ``tests/contract/test_openapi_rules.py``
checks that every response with ``ok`` and ``failed`` lists uses
:class:`BulkFailure` for the failures.
"""

from __future__ import annotations

from pydantic import BaseModel


class BulkFailure(BaseModel):
    """One item a bulk route could not act on."""

    #: The item's id, as the route's ``ok`` items name it.
    id: str
    #: A plain sentence for people. Never a key or a stack trace.
    reason: str
