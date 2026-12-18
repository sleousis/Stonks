"""What "Save to journal" keeps of an answer (CHAT-MSG-10).

An answer can span several stored rows (a turn's text before and after its
tool steps). The note is their text, the sources its figures were checked
against (the ``grounding`` meta, design 9.4) and the as-of time of that
data. Without checked data the as-of time is when the answer was written.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from stonks.assistant.chat_store import MessageRow

#: The longest note body kept: a long answer is cut, never refused.
MAX_BODY = 40_000


@dataclass(frozen=True)
class AnswerNote:
    body: str
    as_of: str
    sources: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])


def _iso(epoch_ms: Any) -> str | None:
    if not isinstance(epoch_ms, int | float) or isinstance(epoch_ms, bool):
        return None
    return datetime.fromtimestamp(epoch_ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sources(grounding: dict[str, Any]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str, str | None]] = set()
    out: list[dict[str, Any]] = []
    for figure in grounding.get("figures") or []:
        source = figure.get("source") if isinstance(figure, dict) else None
        if not isinstance(source, dict) or not source.get("tool"):
            continue
        entry = (str(source["tool"]), str(source.get("key") or ""), _iso(source.get("asOf")))
        if entry in seen:
            continue
        seen.add(entry)
        out.append({"tool": entry[0], "key": entry[1], "as_of": entry[2]})
    return out


def answer_note(rows: Sequence[MessageRow]) -> AnswerNote | None:
    """The note for one answer's rows, oldest first; ``None`` without text."""
    texts = [r.content.strip() for r in rows if r.role == "assistant" and r.content.strip()]
    if not texts:
        return None
    body = "\n\n".join(texts)[:MAX_BODY]
    sources: list[dict[str, Any]] = []
    as_of: str | None = None
    for row in rows:
        grounding = row.meta.get("grounding")
        if not isinstance(grounding, dict):
            continue
        for s in _sources(grounding):
            if s not in sources:
                sources.append(s)
        span = grounding.get("asOf")
        newest = _iso(span.get("newest")) if isinstance(span, dict) else None
        if newest and (as_of is None or newest > as_of):
            as_of = newest
    last = [r for r in rows if r.role == "assistant"][-1]
    return AnswerNote(body=body, as_of=as_of or last.created_at, sources=sources)
