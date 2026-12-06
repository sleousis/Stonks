"""Acceptance of the terms, privacy notice and risk notice (open sign-up,
REQ-ACCT-SIGNUP-19).

``consents`` is append only (triggers): one row per document and version a
person accepted, with the time and client IP. A version bump in
``[accounts.signup]`` makes the document due again for everyone.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal, get_args

from stonks.accounts.audit import AuditLog, iso_now
from stonks.app.errors import ValidationError
from stonks.store.state import SqliteState

ConsentKind = Literal["terms", "privacy", "risk"]
CONSENT_KINDS: tuple[str, ...] = get_args(ConsentKind)


@dataclass(frozen=True)
class ConsentStatus:
    kind: str
    version: int
    accepted_version: int | None
    accepted_at: str | None

    @property
    def due(self) -> bool:
        return self.accepted_version is None or self.accepted_version < self.version


class ConsentService:
    def __init__(self, state: SqliteState) -> None:
        self._state = state

    def status(self, user_id: str, versions: Mapping[str, int]) -> list[ConsentStatus]:
        rows = self._state.sql(
            "SELECT kind, MAX(version) AS version, MAX(accepted_at) AS accepted_at"
            " FROM consents WHERE user_id = ? GROUP BY kind",
            [user_id],
        )
        seen = {r["kind"]: r for r in rows}
        out = []
        for kind in CONSENT_KINDS:
            if kind not in versions:
                continue
            row = seen.get(kind)
            out.append(
                ConsentStatus(
                    kind=kind,
                    version=int(versions[kind]),
                    accepted_version=int(row["version"]) if row else None,
                    accepted_at=row["accepted_at"] if row else None,
                )
            )
        return out

    def due(self, user_id: str, versions: Mapping[str, int]) -> list[str]:
        """Documents whose current version ``user_id`` has not accepted."""
        if not versions:
            return []
        return [s.kind for s in self.status(user_id, versions) if s.due]

    def accept(
        self,
        user_id: str,
        kinds: Iterable[str],
        versions: Mapping[str, int],
        *,
        actor: str,
        ip: str | None = None,
    ) -> list[str]:
        """Record acceptance of the current version of each kind, in the
        caller's transaction or a new one. Returns the kinds recorded
        (already accepted ones are skipped)."""
        wanted = list(dict.fromkeys(kinds))
        unknown = [k for k in wanted if k not in CONSENT_KINDS or k not in versions]
        if unknown or not wanted:
            raise ValidationError("unknown document: " + ", ".join(unknown or ["(none)"]))
        due = set(self.due(user_id, versions))
        recorded = []
        now = iso_now()
        audit = AuditLog(self._state)
        with self._state.transaction():
            for kind in wanted:
                if kind not in due:
                    continue
                version = int(versions[kind])
                self._state.execute(
                    "INSERT INTO consents (user_id, kind, version, accepted_at, ip)"
                    " VALUES (?, ?, ?, ?, ?)",
                    [user_id, kind, version, now, ip],
                )
                audit.record(
                    actor,
                    "consent.accepted",
                    "user",
                    user_id,
                    details={"kind": kind, "version": version},
                    ip=ip,
                )
                recorded.append(kind)
        return recorded
