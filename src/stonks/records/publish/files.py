"""The public files of one record, built from its public layer alone
(REQ-LEAD-PUB-2).

Everything here works from the public entries, the label the owner chose
and the outside timestamps. Nothing here reads the ledger, the portfolio or the
owner, so an amount, a ticker or a name has no way in, and every figure on
the page follows from ``entries.jsonl``:

- ``index.html`` and ``index.el.html``: the page, in English and Greek;
- ``record.json``: the same figures for a program;
- ``entries.jsonl``: the public entries with their hashes, one per line;
- ``timestamps.json``: the outside timestamps and their receipts;
- ``check_record.py``: a small script anyone can run to check all of the
  above without Stonks (REQ-LEAD-PUB-8);
- ``person/...``: the page that counts every record of the same person
  (:mod:`stonks.records.publish.person`), put in a folder of its own.

A withdrawn record keeps one page with its label, its dates and the word
Withdrawn.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import cache
from importlib.resources import files as package_files
from typing import TYPE_CHECKING, Any, Literal

from stonks.insights.track import Proof, proof
from stonks.production.live.stages import REAL_MONEY
from stonks.records.seal import canonical, sha256
from stonks.records.verify import chain_problem

if TYPE_CHECKING:
    from stonks.records.publish.person import PersonRecords

Money = Literal["real_money", "paper"]


#: Where the files of the person's page stand in :class:`PublicFiles`.
PERSON_FOLDER = "person/"
#: A page whose last update is older than this says it is out of date.
STALE_AFTER_DAYS = 35
#: A shorter record shows no yearly rate (REQ-LEAD-PUB-5).
YEAR_DAYS = 365


@dataclass(frozen=True)
class PublicFile:
    name: str
    content: bytes

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()


@dataclass(frozen=True)
class PublicFiles:
    files: tuple[PublicFile, ...]

    @property
    def files_hash(self) -> str:
        """One hash over the name and the SHA-256 of each file. The owner
        publishes exactly what was shown by sending it back."""
        return sha256(canonical(self.hashes))

    @property
    def hashes(self) -> dict[str, str]:
        return {f.name: f.sha256 for f in self.files}

    def folders(self, record: str, person: str) -> dict[str, dict[str, bytes]]:
        """The files by the public folder they go to."""
        out: dict[str, dict[str, bytes]] = {record: {}, person: {}}
        for f in self.files:
            inner = f.name.removeprefix(PERSON_FOLDER)
            out[person if inner != f.name else record][inner] = f.content
        return out

    def as_mapping(self) -> dict[str, bytes]:
        return {f.name: f.content for f in self.files}


@dataclass(frozen=True)
class IndexLine:
    """The comparison index in percent. Only with the data vendor's written
    agreement (REQ-LEAD-PUB-10). ``name`` is what people call the index,
    never a ticker."""

    name: str
    #: The index's return in percent, per session of the record.
    returns_pct: Mapping[str, float]


@dataclass(frozen=True)
class PublicSession:
    session: str
    return_pct: float | None
    stage: str
    corrected: bool
    #: The day it was sealed again after a restore lost it.
    rebuilt_on: str | None = None

    @property
    def money(self) -> Money:
        return "real_money" if self.stage in REAL_MONEY else "paper"


@dataclass(frozen=True)
class PublicRecord:
    """What the page says. Paper and real money are never joined: the
    figures cover one of the two, real money once there is any."""

    label: str
    record: str
    declared_on: str
    start_date: str
    money: Money
    sessions: tuple[PublicSession, ...]
    #: ``(session, growth in percent since the start)`` where there is one.
    growth_pct: tuple[tuple[str, float], ...]
    result_pct: float | None
    #: The yearly rate, ``None`` for a record under 12 months.
    yearly_pct: float | None
    worst_drop_pct: float | None
    proof: Proof
    corrections: int
    #: Paper sessions before real money, which the figures leave out.
    paper_before: int
    #: Market sessions between the first and the last with no entry.
    missing: tuple[str, ...]
    newest_seq: int
    stamped_seq: int | None
    index: IndexLine | None
    index_growth_pct: tuple[tuple[str, float], ...]
    updated_on: date

    @property
    def stale_from(self) -> date:
        """The first day the page is out of date without a new update."""
        return self.updated_on + timedelta(days=STALE_AFTER_DAYS + 1)

    @property
    def rebuilt(self) -> int:
        return sum(1 for s in self.sessions if s.rebuilt_on)

    @property
    def through(self) -> str | None:
        return self.sessions[-1].session if self.sessions else None

    @property
    def index_result_pct(self) -> float | None:
        return self.index_growth_pct[-1][1] if self.index_growth_pct else None


def public_sessions(entries: Sequence[Mapping[str, Any]]) -> list[PublicSession]:
    """Each session with the figures that count now: its newest correction,
    else its own entry."""
    out: dict[str, PublicSession] = {}
    for e in entries:
        if e["kind"] == "session":
            out[e["session"]] = PublicSession(
                e["session"], e["return_pct"], e["stage"], False, e.get("rebuilt_on")
            )
        elif e["kind"] == "correction":
            out[e["session"]] = replace(
                out[e["session"]],
                return_pct=e["return_pct_new"],
                stage=e["stage"],
                corrected=True,
            )
    return [out[k] for k in sorted(out)]


def growth(returns: Sequence[tuple[str, float | None]]) -> tuple[tuple[str, float], ...]:
    """Growth in percent since the start. A session without a return keeps
    the line where it was and gets no point."""
    level = 1.0
    out: list[tuple[str, float]] = []
    for day, pct in returns:
        if pct is None:
            continue
        level *= 1.0 + pct / 100.0
        out.append((day, round((level - 1.0) * 100.0, 4)))
    return tuple(out)


def worst_drop_pct(line: Sequence[tuple[str, float]]) -> float | None:
    """The deepest fall from a peak, in percent and positive."""
    if not line:
        return None
    peak, worst = 100.0, 0.0
    for _, pct in line:
        level = 100.0 + pct
        peak = max(peak, level)
        worst = max(worst, 1.0 - level / peak if peak > 0 else 1.0)
    return round(worst * 100.0, 4)


def yearly_pct(line: Sequence[tuple[str, float]], first: str, last: str) -> float | None:
    """The yearly rate from the first to the last session. ``None`` under
    12 months: a rate worked out from less promises what nobody saw."""
    days = (date.fromisoformat(last) - date.fromisoformat(first)).days
    if not line or days < YEAR_DAYS or line[-1][1] <= -100.0:
        return None
    return round(((1.0 + line[-1][1] / 100.0) ** (365.0 / days) - 1.0) * 100.0, 4)


def missing_sessions(
    entries: Sequence[Mapping[str, Any]], shown: Sequence[PublicSession]
) -> tuple[str, ...]:
    """The market sessions the entries name as missing, between the first
    and the last session shown (REQ-LEAD-SEAL-6)."""
    if not shown:
        return ()
    held = {e["session"] for e in entries if e["kind"] == "session"}
    named = {d for e in entries for d in e.get("missing_before") or ()}
    return tuple(d for d in sorted(named - held) if shown[0].session < d < shown[-1].session)


def build_public_record(
    label: str,
    entries: Sequence[Mapping[str, Any]],
    *,
    stamped_seq: int | None,
    updated_on: date,
    index: IndexLine | None = None,
) -> PublicRecord:
    """The page's figures from the public entries (seq 0 first)."""
    declaration = entries[0]
    every = public_sessions(entries)
    real = [s for s in every if s.money == "real_money"]
    shown = real or every
    line = growth([(s.session, s.return_pct) for s in shown])
    returns = [s.return_pct / 100.0 for s in shown if s.return_pct is not None]
    compared: tuple[tuple[str, float], ...] = ()
    if index is not None:
        compared = growth([(day, index.returns_pct.get(day)) for day, _ in line])
    return PublicRecord(
        label=label,
        record=declaration["record"],
        declared_on=declaration["declared_on"],
        start_date=declaration["start_date"],
        money="real_money" if real else "paper",
        sessions=tuple(shown),
        growth_pct=line,
        result_pct=line[-1][1] if line else None,
        yearly_pct=yearly_pct(line, shown[0].session, shown[-1].session) if shown else None,
        worst_drop_pct=worst_drop_pct(line),
        proof=proof(returns),
        corrections=sum(1 for e in entries if e["kind"] == "correction"),
        paper_before=len(every) - len(real) if real else 0,
        missing=missing_sessions(entries, shown),
        newest_seq=int(entries[-1]["seq"]),
        stamped_seq=stamped_seq,
        index=index if compared else None,
        index_growth_pct=compared,
        updated_on=updated_on,
    )


def _json(value: Any) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def record_json(r: PublicRecord) -> dict[str, Any]:
    out: dict[str, Any] = {
        "label": r.label,
        "record": r.record,
        "state": "published",
        "money": r.money,
        "declared_on": r.declared_on,
        "start_date": r.start_date,
        "through": r.through,
        "updated_on": r.updated_on.isoformat(),
        "sessions": len(r.sessions),
        "paper_sessions_before": r.paper_before,
        "missing_sessions": list(r.missing),
        "rebuilt_sessions": r.rebuilt,
        "result_pct": r.result_pct,
        "yearly_pct": r.yearly_pct,
        "worst_drop_pct": r.worst_drop_pct,
        "proof": {"sessions": r.proof.sessions, "needed": r.proof.needed, "proven": r.proof.proven},
        "corrections": r.corrections,
        "newest_seq": r.newest_seq,
        "stamped_seq": r.stamped_seq,
        "growth_pct": [{"session": d, "pct": v} for d, v in r.growth_pct],
        "index": None,
    }
    if r.index is not None:
        out["index"] = {
            "name": r.index.name,
            "result_pct": r.index_result_pct,
            "growth_pct": [{"session": d, "pct": v} for d, v in r.index_growth_pct],
        }
    return out


@cache
def check_script() -> bytes:
    """The check script, the same for every record."""
    here = package_files("stonks.records.publish") / "assets" / "check_record.py"
    return here.read_bytes().replace(b"\r\n", b"\n")


def person_files(person: PersonRecords) -> tuple[PublicFile, ...]:
    from stonks.records.publish.page import render_person

    return (
        PublicFile("index.html", render_person(person, "en").encode("utf-8")),
        PublicFile("index.el.html", render_person(person, "el").encode("utf-8")),
        PublicFile("records.json", _json(person.as_json())),
    )


def published_files(
    label: str,
    entries: Sequence[Mapping[str, Any]],
    stamps: Sequence[Mapping[str, Any]],
    *,
    person: PersonRecords,
    index: IndexLine | None = None,
) -> PublicFiles:
    """The files of a published record. ``entries`` are the public payloads
    with their ``public_hash``, oldest first. ``person`` counts every
    record of the same person, this one as public."""
    from stonks.records.publish.page import render_page

    if (problem := chain_problem(entries)) is not None:
        raise ValueError(problem)
    stamped = [int(s["seq"]) for s in stamps]
    record = build_public_record(
        label,
        entries,
        stamped_seq=max(stamped) if stamped else None,
        updated_on=person.updated_on,
        index=index,
    )
    lines = "".join(canonical(e) + "\n" for e in entries)
    return PublicFiles(
        (
            PublicFile("index.html", render_page(record, "en", person).encode("utf-8")),
            PublicFile("index.el.html", render_page(record, "el", person).encode("utf-8")),
            PublicFile("record.json", _json(record_json(record))),
            PublicFile("entries.jsonl", lines.encode("ascii")),
            PublicFile("timestamps.json", _json(list(stamps))),
            PublicFile("check_record.py", check_script()),
            *(PublicFile(PERSON_FOLDER + f.name, f.content) for f in person_files(person)),
        )
    )


def withdrawn_files(
    label: str, *, start_date: str, through: str | None, withdrawn_on: date
) -> PublicFiles:
    """What stays after the owner withdraws: the label, the dates and the
    word Withdrawn. No figure, no hash and no proof."""
    from stonks.records.publish.page import Lang, render_withdrawn

    pages: dict[str, Lang] = {
        "index.html": "en",
        "index.el.html": "el",
    }
    return PublicFiles(
        tuple(
            PublicFile(
                name,
                render_withdrawn(
                    label,
                    start_date=start_date,
                    through=through,
                    withdrawn_on=withdrawn_on.isoformat(),
                    lang=lang,
                ).encode("utf-8"),
            )
            for name, lang in pages.items()
        )
    )
