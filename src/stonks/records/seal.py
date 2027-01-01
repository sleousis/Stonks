"""Declare a record, seal its sessions and its corrections.

Every entry has a private and a public layer (REQ-LEAD-SEAL-2):

- private: ``payload`` plus a secret random ``salt``;
  ``private_hash = sha256(salt + canonical(payload))``;
- public: :func:`public_payload` of the private payload, which carries the
  private hash and the public hash of the entry before it;
  ``public_hash = sha256(canonical(public payload))``.

Seq 0 is the declaration. A session is sealed only after the declaration
day and on or after the start date, strictly after the last sealed session
(REQ-LEAD-SEAL-1). A change in the ledger of a sealed session adds a
correction entry with the old and the new facts and the reason
(REQ-LEAD-SEAL-5). Nothing here ever updates or deletes a row.

A session entry also names each session of the market since the one before
it that has no entry (``missing_before``), so a gap is sealed too. A session
that a restore from a backup lost can still be sealed, and only as an entry
that carries the day it was rebuilt (``rebuilt_on``, REQ-LEAD-SEAL-6,
:mod:`stonks.records.restores`).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.records.ledger import Facts, SessionLedger, session_facts, session_return
from stonks.store.state import SqliteState

#: What a session entry says about itself, beside the facts of the ledger.
ENTRY_NOTES = frozenset({"kind", "rebuilt_on", "missing_before"})
#: The public hash before the first entry.
GENESIS = "0" * 64
#: The version of the public payload shape. Version 1 named the comparison
#: index by its ticker in the declaration. Version 2 leaves it out, because
#: a public record holds no ticker (REQ-LEAD-PUB-2).
PUBLIC_VERSION = 2


_DAY = timedelta(days=1)


class RecordError(ValueError):
    """A request that breaks a rule of records (a session before the
    declaration, a correction without a reason, ...)."""


@dataclass(frozen=True)
class Record:
    id: str
    portfolio_id: str
    name: str
    benchmark: str
    start_date: date
    versions: dict[str, str]
    rules: dict[str, Any]
    declared_by: str
    declared_at: str

    @property
    def declared_on(self) -> date:
        return date.fromisoformat(self.declared_at[:10])


@dataclass(frozen=True)
class SealedEntry:
    record_id: str
    seq: int
    kind: str
    session: str
    private: dict[str, Any]
    salt: str
    private_hash: str
    public: dict[str, Any]
    prev_hash: str
    public_hash: str
    created_at: str


# ---- hashing --------------------------------------------------------------------------


def canonical(value: Any) -> str:
    """One text per value: sorted keys, no spaces, plain ASCII."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def private_hash(salt: str, payload: Mapping[str, Any]) -> str:
    return sha256(salt + canonical(payload))


def _pct(value: float | None) -> float | None:
    return None if value is None else round(value * 100.0, 6)


def public_payload(
    record_id: str,
    seq: int,
    payload: Mapping[str, Any],
    hashed: str,
    prev_hash: str,
    *,
    version: int = PUBLIC_VERSION,
) -> dict[str, Any]:
    """The public entry of a private ``payload``: percentages, dates,
    stage and counts, never an amount, a ticker or a version."""
    kind = payload["kind"]
    out: dict[str, Any] = {
        "v": version,
        "record": record_id,
        "seq": seq,
        "kind": kind,
        "private_hash": hashed,
        "prev_hash": prev_hash,
    }
    if kind == "declare":
        out |= {
            "declared_on": str(payload["declared_at"])[:10],
            "start_date": payload["start_date"],
        }
        if version == 1:
            out["benchmark"] = payload["benchmark"]
    elif kind == "session":
        out |= {
            "session": payload["session"],
            "return_pct": _pct(session_return(payload)),
            "stage": payload["stage"],
            "fills": len(payload["fills"]),
            "cash_flows": len(payload["cash_flows"]),
        }
        for note in ("rebuilt_on", "missing_before"):
            if payload.get(note):
                out[note] = payload[note]
    else:
        new = payload["new"]
        out |= {
            "session": payload["session"],
            "corrects": payload["corrects"],
            "return_pct_old": _pct(session_return(payload["old"])),
            "return_pct_new": _pct(session_return(new)),
            "stage": new["stage"],
            "fills": len(new["fills"]),
            "cash_flows": len(new["cash_flows"]),
        }
    return out


# ---- reading --------------------------------------------------------------------------


def records_enabled(state: SqliteState) -> bool:
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'records'")
    return bool(rows)


def _record(row: Any) -> Record:
    return Record(
        id=row["id"],
        portfolio_id=row["portfolio_id"],
        name=row["name"],
        benchmark=row["benchmark"],
        start_date=date.fromisoformat(row["start_date"]),
        versions=json.loads(row["versions_json"]),
        rules=json.loads(row["rules_json"]),
        declared_by=row["declared_by"],
        declared_at=row["declared_at"],
    )


def get_record(state: SqliteState, record_id: str) -> Record:
    rows = state.sql("SELECT * FROM records WHERE id = ?", [record_id])
    if not rows:
        raise RecordError(f"no record {record_id}")
    return _record(rows[0])


def list_records(state: SqliteState, portfolio_id: str | None = None) -> list[Record]:
    if not records_enabled(state):
        return []
    if portfolio_id is None:
        rows = state.sql("SELECT * FROM records ORDER BY declared_at, id")
    else:
        rows = state.sql(
            "SELECT * FROM records WHERE portfolio_id = ? ORDER BY declared_at, id",
            [portfolio_id],
        )
    return [_record(r) for r in rows]


def list_entries(state: SqliteState, record_id: str) -> list[SealedEntry]:
    """Both layers of every entry, by seq. A seq missing from one layer is
    left out here: :func:`stonks.records.verify.verify_record` reports it."""
    private = {
        int(r["seq"]): r
        for r in state.sql(
            "SELECT * FROM record_private WHERE record_id = ? ORDER BY seq", [record_id]
        )
    }
    public = {
        int(r["seq"]): r
        for r in state.sql(
            "SELECT * FROM record_public WHERE record_id = ? ORDER BY seq", [record_id]
        )
    }
    out: list[SealedEntry] = []
    for seq in sorted(private.keys() & public.keys()):
        p, q = private[seq], public[seq]
        out.append(
            SealedEntry(
                record_id=record_id,
                seq=seq,
                kind=p["kind"],
                session=p["session"],
                private=json.loads(p["payload_json"]),
                salt=p["salt"],
                private_hash=p["private_hash"],
                public=json.loads(q["payload_json"]),
                prev_hash=q["prev_hash"],
                public_hash=q["public_hash"],
                created_at=p["created_at"],
            )
        )
    return out


def effective_facts(entries: Sequence[SealedEntry]) -> dict[str, Facts]:
    """Per session, the facts that count now: the newest correction's new
    facts, else the session entry's."""
    out: dict[str, Facts] = {}
    for e in entries:
        if e.kind == "session":
            out[e.session] = facts_of(e.private)
        elif e.kind == "correction":
            out[e.session] = dict(e.private["new"])
    return out


def facts_of(payload: Mapping[str, Any]) -> Facts:
    """The ledger's facts in a private session entry."""
    return {k: v for k, v in payload.items() if k not in ENTRY_NOTES}


# ---- writing --------------------------------------------------------------------------


def _append(
    state: SqliteState, record_id: str, payload: Mapping[str, Any], session: str, clock: Clock
) -> SealedEntry:
    """Seal ``payload`` as the next entry of the record, both layers in one
    transaction."""
    with state.transaction():
        last = state.sql(
            "SELECT seq, public_hash FROM record_public WHERE record_id = ?"
            " ORDER BY seq DESC LIMIT 1",
            [record_id],
        )
        seq = int(last[0]["seq"]) + 1 if last else 0
        prev = str(last[0]["public_hash"]) if last else GENESIS
        salt = secrets.token_hex(32)
        hashed = private_hash(salt, payload)
        public = public_payload(record_id, seq, payload, hashed, prev)
        public_hashed = sha256(canonical(public))
        now = iso_now(clock)
        state.execute(
            "INSERT INTO record_private (record_id, seq, kind, session, payload_json, salt,"
            " private_hash, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [record_id, seq, payload["kind"], session, canonical(payload), salt, hashed, now],
        )
        state.execute(
            "INSERT INTO record_public (record_id, seq, kind, session, payload_json,"
            " prev_hash, public_hash, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [record_id, seq, payload["kind"], session, canonical(public), prev, public_hashed, now],
        )
    return SealedEntry(
        record_id=record_id,
        seq=seq,
        kind=str(payload["kind"]),
        session=session,
        private=dict(payload),
        salt=salt,
        private_hash=hashed,
        public=public,
        prev_hash=prev,
        public_hash=public_hashed,
        created_at=now,
    )


def declaration_payload(record: Record) -> dict[str, Any]:
    """The private payload of seq 0, worked out from the ``records`` row."""
    return {
        "kind": "declare",
        "record": record.id,
        "portfolio_id": record.portfolio_id,
        "name": record.name,
        "benchmark": record.benchmark,
        "start_date": record.start_date.isoformat(),
        "versions": dict(sorted(record.versions.items())),
        "rules": record.rules,
        "declared_by": record.declared_by,
        "declared_at": record.declared_at,
    }


def declare_record(
    state: SqliteState,
    *,
    portfolio_id: str,
    name: str,
    benchmark: str,
    start_date: date,
    versions: Mapping[str, str],
    rules: Mapping[str, Any],
    actor: str,
    clock: Clock = SYSTEM_CLOCK,
) -> Record:
    """Declare a record before its first session (REQ-LEAD-SEAL-1). The
    start date must come after the declaration day, so no session from
    before it can ever be part of the record. The rules are sealed with
    it: when its reports are written, its quit rule and what its tests
    expect are fixed here (REQ-LEAD-PROOF-2)."""
    from stonks.records.reports import fixed_rules

    declared_at = iso_now(clock)
    if start_date.isoformat() <= declared_at[:10]:
        raise RecordError(
            f"a record starts after the day it is declared: pick a start after {declared_at[:10]}"
        )
    if not name.strip() or not benchmark.strip():
        raise RecordError("a record needs a name and a comparison index")
    if not versions:
        raise RecordError("a record names at least one strategy version")
    if not state.sql("SELECT 1 FROM portfolios WHERE id = ?", [portfolio_id]):
        raise RecordError(f"no portfolio {portfolio_id}")
    record = Record(
        id=f"rec_{uuid.uuid4().hex[:16]}",
        portfolio_id=portfolio_id,
        name=name.strip(),
        benchmark=benchmark.strip(),
        start_date=start_date,
        versions={str(k): str(v) for k, v in versions.items()},
        rules=fixed_rules(state, portfolio_id, start_date, versions, rules),
        declared_by=actor,
        declared_at=declared_at,
    )
    with state.transaction():
        state.execute(
            "INSERT INTO records (id, portfolio_id, name, benchmark, start_date, versions_json,"
            " rules_json, declared_by, declared_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                record.id,
                record.portfolio_id,
                record.name,
                record.benchmark,
                record.start_date.isoformat(),
                canonical(dict(sorted(record.versions.items()))),
                canonical(record.rules),
                record.declared_by,
                record.declared_at,
            ],
        )
        _append(state, record.id, declaration_payload(record), record.declared_at[:10], clock)
    return record


def seal_session(
    state: SqliteState, record_id: str, session: date, *, clock: Clock = SYSTEM_CLOCK
) -> SealedEntry:
    """Seal one session of the record from the ledger (REQ-LEAD-SEAL-2)."""
    record = get_record(state, record_id)
    ledger = SessionLedger(state, record.portfolio_id)
    return _seal(state, record, session, _sealed_sessions(state, record_id), ledger, clock)


def _sealed_sessions(state: SqliteState, record_id: str) -> set[str]:
    """The sessions the record holds an entry of its own for."""
    rows = state.sql(
        "SELECT session FROM record_private WHERE record_id = ? AND kind = 'session'",
        [record_id],
    )
    return {str(r["session"]) for r in rows}


def _seal(
    state: SqliteState,
    record: Record,
    session: date,
    sealed: Collection[str],
    ledger: SessionLedger,
    clock: Clock,
) -> SealedEntry:
    """:func:`seal_session` with the ledger already read. ``sealed`` names
    the sessions sealed before this one."""
    if session <= record.declared_on or session < record.start_date:
        raise RecordError(
            f"{session} is before the record starts ({record.start_date}):"
            " a record holds no session from before its declaration"
        )
    from stonks.records.restores import market_sessions, was_lost

    key, last = session.isoformat(), max(sealed, default=None)
    rebuilt = key not in sealed and was_lost(state, record, session)
    if last is not None and key <= last and not rebuilt:
        raise RecordError(f"{session} is not after the last sealed session {last}")
    facts = ledger.facts(session, record.versions)
    if facts is None:
        raise RecordError(f"the portfolio has no value for {session} yet")
    payload: dict[str, Any] = {"kind": "session", **facts}
    if rebuilt:
        payload["rebuilt_on"] = iso_now(clock)[:10]
    if last is None or key > last:
        after = record.start_date if last is None else date.fromisoformat(last) + _DAY
        missing = [d.isoformat() for d in market_sessions(record, after, session - _DAY)]
        if missing := [d for d in missing if d not in sealed]:
            payload["missing_before"] = missing
    return _append(state, record.id, payload, key, clock)


def _auto_reason(old: Facts, new: Facts) -> str:
    """A plain reason for a correction the seal found itself."""
    parts: list[str] = []
    if old.get("fills") != new.get("fills"):
        parts.append("a late or corrected fill")
    if old.get("cash_flows") != new.get("cash_flows"):
        parts.append("a corrected deposit or withdrawal")
    if old.get("base_value") != new.get("base_value"):
        parts.append("the session before it was corrected")
    if old.get("value") != new.get("value") and not parts:
        parts.append("a corrected value (for example a dividend the broker corrected)")
    if old.get("stage") != new.get("stage"):
        parts.append("a corrected stage")
    return ", ".join(parts) or "a corrected figure"


def _correction(
    session: str, corrects: int, old: Facts, new: Facts, reason: str | None
) -> dict[str, Any]:
    return {
        "kind": "correction",
        "session": session,
        "corrects": corrects,
        "old": old,
        "new": new,
        "reason": (reason or _auto_reason(old, new)).strip(),
    }


def add_correction(
    state: SqliteState,
    record_id: str,
    session: date,
    *,
    reason: str | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> SealedEntry | None:
    """Seal a correction of a sealed session whose ledger facts changed
    (REQ-LEAD-SEAL-5): the old and the new facts and the reason, so both
    stay visible. ``None`` when nothing changed. Without ``reason`` the
    seal names what changed."""
    if reason is not None and not reason.strip():
        raise RecordError("a correction needs a reason")
    record = get_record(state, record_id)
    entries = list_entries(state, record_id)
    key = session.isoformat()
    original = next((e for e in entries if e.kind == "session" and e.session == key), None)
    if original is None:
        raise RecordError(f"{session} is not a sealed session of this record")
    old = effective_facts(entries)[key]
    new = session_facts(state, record.portfolio_id, session, record.versions)
    if new is None or canonical(new) == canonical(old):
        return None
    return _append(state, record_id, _correction(key, original.seq, old, new, reason), key, clock)


def seal_due(
    state: SqliteState, record_id: str, through: date, *, clock: Clock = SYSTEM_CLOCK
) -> list[SealedEntry]:
    """Bring the record up to date: correct each sealed session whose
    ledger facts changed, oldest first (a corrected day moves the base of
    the day after, which is corrected next), then seal every new session
    up to ``through``. A session that a restore lost and that the ledger
    holds again is sealed too, marked rebuilt (REQ-LEAD-SEAL-6). Run after
    each trading run, so the ledger and the chain are read once however many
    sessions the record has."""
    from stonks.records.restores import was_lost

    record = get_record(state, record_id)
    ledger = SessionLedger(state, record.portfolio_id)
    out: list[SealedEntry] = []
    entries = list_entries(state, record_id)
    effective = effective_facts(entries)
    originals = {e.session: e.seq for e in entries if e.kind == "session"}
    for key in sorted(originals):
        new = ledger.facts(date.fromisoformat(key), record.versions)
        old = effective[key]
        if new is None or canonical(new) == canonical(old):
            continue
        payload = _correction(key, originals[key], old, new, None)
        out.append(_append(state, record_id, payload, key, clock))
    sealed = set(originals)
    for day in ledger.sessions():
        key = day.isoformat()
        if day > through or day <= record.declared_on or day < record.start_date:
            continue
        if key in sealed:
            continue
        if sealed and key <= max(sealed) and not was_lost(state, record, day):
            continue
        out.append(_seal(state, record, day, sealed, ledger, clock))
        sealed.add(key)
    return out
