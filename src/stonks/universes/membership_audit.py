"""Who changed a universe's members, and how (REQ-DATA-UNI-10, P41).

A refresh rewrites a universe's membership and an index import rewrites
an index's constituents. Both write one ``audit_log`` row that names the
actor, the universe or index id and the members added and removed.

:class:`MemberDiff` is the change itself. Long lists are cut to
:data:`AUDIT_TICKER_LIMIT` names each, and the row keeps the full counts,
so a refresh of an exchange universe with thousands of names stays a
small row.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

#: The most tickers one audit row lists per side. The counts are exact.
AUDIT_TICKER_LIMIT = 200


@dataclass(frozen=True)
class MemberDiff:
    """Tickers that joined and left, each sorted."""

    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()

    @classmethod
    def between(cls, before: Iterable[str], after: Iterable[str]) -> MemberDiff:
        old, new = set(before), set(after)
        return cls(added=tuple(sorted(new - old)), removed=tuple(sorted(old - new)))

    @property
    def changed(self) -> bool:
        return bool(self.added or self.removed)

    def details(self, limit: int = AUDIT_TICKER_LIMIT) -> dict[str, Any]:
        """The audit row's ``details``: both lists (cut at ``limit``), their
        full counts and ``truncated`` when a list was cut."""
        return {
            "added": list(self.added[:limit]),
            "removed": list(self.removed[:limit]),
            "added_count": len(self.added),
            "removed_count": len(self.removed),
            "truncated": len(self.added) > limit or len(self.removed) > limit,
        }


def membership_details(
    diff: MemberDiff,
    *,
    reason: str | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """``diff.details()`` plus the reason and any extra fields."""
    out = {**(extra or {}), **diff.details()}
    if reason:
        out["reason"] = reason
    return out
