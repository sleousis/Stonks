"""The public files of one record, built from its public layer alone
(REQ-LEAD-PUB-2).

Everything here works from the public entries, the label the owner chose
and the outside timestamps. Nothing reads the ledger, the portfolio or the
owner, so an amount, a ticker or a name has no way in, and every figure on
the page follows from ``entries.jsonl``:

- ``index.html`` and ``index.el.html``: the page, in English and Greek;
- ``record.json``: the same figures for a program;
- ``entries.jsonl``: the public entries with their hashes, one per line;
- ``timestamps.json``: the outside timestamps and their receipts.

A withdrawn record keeps one page with its label, its dates and the word
Withdrawn.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from stonks.insights.track import Proof, proof
from stonks.production.live.stages import REAL_MONEY
from stonks.records.seal import canonical, sha256
from stonks.records.verify import chain_problem

Money = Literal["real_money", "paper"]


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
    worst_drop_pct: float | None
    proof: Proof
    corrections: int
    #: Paper sessions before real money, which the figures leave out.
    paper_before: int
    newest_seq: int
    stamped_seq: int | None
    index: IndexLine | None
    index_growth_pct: tuple[tuple[str, float], ...]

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
            out[e["session"]] = PublicSession(e["session"], e["return_pct"], e["stage"], False)
        elif e["kind"] == "correction":
            out[e["session"]] = PublicSession(e["session"], e["return_pct_new"], e["stage"], True)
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


def build_public_record(
    label: str,
    entries: Sequence[Mapping[str, Any]],
    *,
    stamped_seq: int | None,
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
        worst_drop_pct=worst_drop_pct(line),
        proof=proof(returns),
        corrections=sum(1 for e in entries if e["kind"] == "correction"),
        paper_before=len(every) - len(real) if real else 0,
        newest_seq=int(entries[-1]["seq"]),
        stamped_seq=stamped_seq,
        index=index if compared else None,
        index_growth_pct=compared,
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
        "sessions": len(r.sessions),
        "paper_sessions_before": r.paper_before,
        "result_pct": r.result_pct,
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


def published_files(
    label: str,
    entries: Sequence[Mapping[str, Any]],
    stamps: Sequence[Mapping[str, Any]],
    *,
    index: IndexLine | None = None,
) -> PublicFiles:
    """The files of a published record. ``entries`` are the public payloads
    with their ``public_hash``, oldest first."""
    from stonks.records.publish.page import render_page

    if (problem := chain_problem(entries)) is not None:
        raise ValueError(problem)
    stamped = [int(s["seq"]) for s in stamps]
    record = build_public_record(
        label, entries, stamped_seq=max(stamped) if stamped else None, index=index
    )
    lines = "".join(canonical(e) + "\n" for e in entries)
    return PublicFiles(
        (
            PublicFile("index.html", render_page(record, "en").encode("utf-8")),
            PublicFile("index.el.html", render_page(record, "el").encode("utf-8")),
            PublicFile("record.json", _json(record_json(record))),
            PublicFile("entries.jsonl", lines.encode("ascii")),
            PublicFile("timestamps.json", _json(list(stamps))),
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
