"""``stonks record verify``: work out both layers of every sealed entry
again from the ledger and name the first session that was changed,
removed, added or reordered (REQ-LEAD-SEAL-3).

The checks, entry by entry:

1. Both layers hold the same seqs, 0 to n without a gap.
2. The private hash is SHA-256 of the salt and the private payload, and the
   row's kind and session match the payload.
3. The public payload is exactly :func:`stonks.records.seal.public_payload`
   of the private one, its hash is right, and it points at the public hash
   of the entry before it.
4. Sessions come in order, each at most once, after the declaration. Only
   a session that a restore lost may come later, marked rebuilt.
5. The declaration matches the ``records`` row. A correction's old facts
   are the facts that counted before it. The facts that count now for each
   session are what the ledger says today, and every session the ledger
   holds between the start and the last sealed session was sealed.

The triggers already refuse changes, but the owner of the file can drop a
trigger. A chain rebuilt in full from an edited ledger is beyond what one
PC can prove: that is what outside timestamps are for (REQ-LEAD-SEAL-4).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any, Literal

from stonks.records.ledger import ledger_sessions, session_facts
from stonks.records.restores import was_lost
from stonks.records.seal import (
    GENESIS,
    PUBLIC_VERSION,
    Facts,
    canonical,
    declaration_payload,
    facts_of,
    get_record,
    private_hash,
    public_payload,
    sha256,
)
from stonks.store.state import SqliteState

ProblemKind = Literal["changed", "removed", "added", "reordered"]


@dataclass(frozen=True)
class Problem:
    session: str
    kind: ProblemKind
    detail: str
    seq: int | None = None


@dataclass(frozen=True)
class VerifyResult:
    record_id: str
    entries: int
    sessions: int
    problems: tuple[Problem, ...] = field(default=())

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def first(self) -> Problem | None:
        """The problem of the earliest session."""
        return min(self.problems, key=lambda p: (p.session, p.seq or 0), default=None)

    def as_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "ok": self.ok,
            "entries": self.entries,
            "sessions": self.sessions,
            "first": asdict(self.first) if self.first else None,
            "problems": [asdict(p) for p in self.problems],
        }


def _rows(state: SqliteState, table: str, record_id: str) -> dict[int, Any]:
    rows = state.sql(f"SELECT * FROM {table} WHERE record_id = ? ORDER BY seq", [record_id])
    return {int(r["seq"]): r for r in rows}


def _load(text: str) -> Any:
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def chain_problem(entries: Sequence[Mapping[str, Any]]) -> str | None:
    """What is wrong with a public chain read on its own, or ``None``. Each
    entry is a public payload with its ``public_hash``, oldest first."""
    if not entries or entries[0].get("kind") != "declare":
        return "the public entries do not start with the declaration"
    prev = GENESIS
    for i, entry in enumerate(entries):
        payload = {k: v for k, v in entry.items() if k != "public_hash"}
        if entry.get("seq") != i:
            return f"public entry {i} is missing or out of order"
        if sha256(canonical(payload)) != entry.get("public_hash"):
            return f"public entry {i} does not match its hash"
        if entry.get("prev_hash") != prev:
            return f"public entry {i} does not follow the one before it"
        prev = str(entry["public_hash"])
    return None


def verify_record(state: SqliteState, record_id: str) -> VerifyResult:
    record = get_record(state, record_id)
    private = _rows(state, "record_private", record_id)
    public = _rows(state, "record_public", record_id)
    problems: list[Problem] = []

    def flag(session: str, kind: ProblemKind, detail: str, seq: int | None = None) -> None:
        problems.append(Problem(session, kind, detail, seq))

    def session_of(seq: int) -> str:
        row = private.get(seq) or public.get(seq)
        payload = _load(row["payload_json"]) if row is not None else None
        if isinstance(payload, dict) and isinstance(payload.get("session"), str):
            return str(payload["session"])
        return str(row["session"]) if row is not None else record.declared_on.isoformat()

    # 1. the same seqs in both layers, without a gap
    seqs = sorted(private.keys() | public.keys())
    for seq in seqs:
        if seq not in private or seq not in public:
            layer = "private" if seq not in private else "public"
            flag(session_of(seq), "removed", f"entry {seq} is missing from the {layer} layer", seq)
    for i, seq in enumerate(seqs):
        if seq != i:
            flag(session_of(seq), "removed", f"an entry before entry {seq} is missing", seq)
            break

    prev_hash = GENESIS
    effective: dict[str, Facts] = {}
    session_seq: dict[str, int] = {}
    last_session: str | None = None
    declared = canonical(declaration_payload(record))
    for seq in seqs:
        p, q = private.get(seq), public.get(seq)
        if p is None or q is None:
            prev_hash = q["public_hash"] if q is not None else prev_hash
            continue
        payload = _load(p["payload_json"])
        session = session_of(seq)
        if not isinstance(payload, dict):
            flag(session, "changed", f"entry {seq}: the private entry cannot be read", seq)
            prev_hash = q["public_hash"]
            continue
        # 2. the private layer
        if private_hash(p["salt"], payload) != p["private_hash"]:
            flag(session, "changed", f"entry {seq}: the private entry does not match its hash", seq)
        if payload.get("kind") != p["kind"] or p["kind"] != q["kind"]:
            flag(session, "changed", f"entry {seq}: the kind was changed", seq)
        row_session = record.declared_at[:10] if payload.get("kind") == "declare" else session
        if p["session"] != row_session or q["session"] != row_session:
            flag(session, "changed", f"entry {seq}: the date was changed", seq)
        # 3. the public layer
        stored = _load(q["payload_json"])
        version = stored.get("v") if isinstance(stored, dict) else None
        expected = public_payload(
            record_id,
            seq,
            payload,
            p["private_hash"],
            prev_hash,
            version=1 if version == 1 else PUBLIC_VERSION,
        )
        if stored != expected:
            flag(session, "changed", f"entry {seq}: the public entry does not follow", seq)
        if sha256(canonical(stored)) != q["public_hash"]:
            flag(session, "changed", f"entry {seq}: the public entry does not match its hash", seq)
        if q["prev_hash"] != prev_hash:
            flag(session, "changed", f"entry {seq}: the chain to the entry before is broken", seq)
        prev_hash = q["public_hash"]
        # 4 and 5. order and content
        kind = payload.get("kind")
        if kind == "declare":
            if seq != 0 or canonical(payload) != declared:
                flag(session, "changed", "the declaration does not match the record", seq)
            continue
        if seq == 0:
            flag(session, "changed", "the first entry is not the declaration", seq)
        if session <= record.declared_on.isoformat() or session < record.start_date.isoformat():
            flag(session, "added", f"entry {seq} is a session from before the declaration", seq)
        if kind == "session":
            if session in session_seq:
                flag(session, "added", f"entry {seq} seals {session} a second time", seq)
            elif payload.get("rebuilt_on"):
                # only what a restore lost may come back, and never silently
                if not was_lost(state, record, date.fromisoformat(session)):
                    flag(
                        session,
                        "added",
                        f"entry {seq} says it was rebuilt, but no restore lost {session}",
                        seq,
                    )
            elif last_session is not None and session < last_session:
                flag(session, "reordered", f"entry {seq} comes after {last_session}", seq)
            for day in payload.get("missing_before") or ():
                if day in session_seq or day >= session:
                    flag(session, "changed", f"entry {seq} calls {day} missing, and it is not", seq)
            session_seq.setdefault(session, seq)
            last_session = max(last_session or session, session)
            effective[session] = facts_of(payload)
        elif kind == "correction":
            corrects = payload.get("corrects")
            if session not in session_seq or session_seq[session] != corrects:
                flag(session, "reordered", f"entry {seq} corrects a session not sealed before", seq)
            elif canonical(payload.get("old")) != canonical(effective.get(session)):
                flag(session, "changed", f"entry {seq}: the old figures do not match", seq)
            if isinstance(payload.get("new"), dict):
                effective[session] = dict(payload["new"])
        else:
            flag(session, "changed", f"entry {seq} has an unknown kind", seq)

    # 5. the facts that count now against the ledger
    for session, facts in effective.items():
        now = session_facts(
            state, record.portfolio_id, date.fromisoformat(session), record.versions
        )
        if now is None:
            flag(session, "added", f"the ledger holds no session {session}", session_seq[session])
        elif canonical(now) != canonical(facts):
            flag(
                session,
                "changed",
                f"the ledger of {session} differs from the seal and no correction was sealed",
                session_seq[session],
            )
    if last_session is not None:
        for day in ledger_sessions(state, record.portfolio_id):
            key = day.isoformat()
            if day <= record.declared_on or day < record.start_date or key > last_session:
                continue
            if key not in effective:
                flag(key, "removed", f"the session {key} is in the ledger but not sealed")

    return VerifyResult(
        record_id=record_id,
        entries=len(seqs),
        sessions=len(session_seq),
        problems=tuple(problems),
    )
