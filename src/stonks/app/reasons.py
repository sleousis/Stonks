"""The reason a person gives with a change (P41, REQ-API-WRITE-4).

Every route that changes a status, a risk limit or an order asks for one,
and so do the ops actions that change state (Run now, a restore). The body
model declares ``reason: Reason``, so a missing or blank reason is a 422
before anything runs.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, StringConstraints

from stonks.app.errors import ValidationError
from stonks.auth.principal import Principal

#: Required text, spaces trimmed, at most 500 characters.
Reason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
    Field(description="Why, kept in the audit log."),
]
#: The same, with room for a longer note (status changes).
LongReason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2_000),
    Field(description="Why, kept in the status history and the audit log."),
]
#: A data load, a clean-up or a backup a person starts needs a reason
#: (REQ-QUAL-LIFT-2). The scheduler and the deployer start the same work many
#: times a day through the same routes, and their own actor says why.
PersonReason = Annotated[
    str | None,
    StringConstraints(strip_whitespace=True, max_length=500),
    Field(description="Why, kept in the audit log. Required when a person asks, 422 without it."),
]


def person_reason(principal: Principal, reason: str | None) -> str | None:
    """``reason``, or a 422 when a person gave none."""
    if reason:
        return reason
    if principal.kind == "human":
        raise ValidationError("reason: say why you do this. It is kept in the audit log")
    return None
