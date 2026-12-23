"""The "How trustworthy the history is" section of a backtest tear sheet
(REQ-LEAD-HIST-2, -3): which years read statements or estimates that are
not point in time, each year's mix of evidence grades, and the years in
which delisted names had a value less often than active ones."""

from __future__ import annotations

from typing import Any

from stonks.reporting.html import e, table

__all__ = ["render_evidence_section"]

_GRADE_WORDS = {
    "as_filed": "read from the filing",
    "seen_live": "kept at filing",
    "loaded_later": "loaded later",
    "date_assumed": "date assumed",
}
#: What a result reads, with the words of its per-year table.
_KINDS = {
    "statements": "statement values",
    "sectors": "sector labels",
    "estimates": "analyst estimates",
}
_TABLE_WORDS = {
    "income_statement": "Income statement",
    "balance_sheet": "Balance sheet",
    "cash_flow_statement": "Cash flow statement",
}


def _mix(kind: str, counts: dict[str, int], total: int) -> str:
    # sector labels and estimates are never filed, only kept
    words = _GRADE_WORDS if kind == "statements" else _GRADE_WORDS | {"seen_live": "kept that year"}
    shares = sorted(counts.items(), key=lambda kv: -kv[1])
    return ", ".join(f"{words.get(g, g)} {n / (total or 1):.0%}" for g, n in shares)


def _share(part: int, whole: int) -> str:
    return f"{part / whole:.0%}" if whole else "-"


def render_evidence_section(evidence: dict[str, Any] | None) -> str:
    """One ``<section>`` from :meth:`stonks.lab.evidence.EvidenceReport.to_dict`.
    Empty for ``None`` (the strategy reads no statements or estimates)."""
    if not evidence:
        return ""
    parts = [f"<p>{e(evidence.get('sentence') or '')}</p>"]
    non_us = evidence.get("non_us")
    if non_us and non_us.get("sentence"):
        parts.append(f'<p class="muted">{e(non_us["sentence"])}</p>')
    for kind, words in _KINDS.items():
        grades = [
            [e(str(g["year"])), e(_mix(kind, g.get("counts") or {}, int(g.get("total") or 0)))]
            for g in evidence.get(kind) or []
        ]
        if grades:
            parts.append(table(["year", words], grades, f"no {words}"))
    rows = []
    for name, years in (evidence.get("by_table") or {}).items():
        for c in years:
            rows.append(
                [
                    e(_TABLE_WORDS.get(name, name)),
                    e(str(c["year"])),
                    e(_share(c["active_with_value"], c["active"])),
                    e(_share(c["delisted_with_value"], c["delisted"])),
                    e("fewer delisted names" if c.get("warn") else ""),
                ]
            )
    if rows:
        parts.append(
            table(
                ["input", "year", "active with a value", "delisted with a value", ""],
                rows,
                "no members",
            )
        )
    return (
        '<section class="evidence"><h2>How trustworthy the history is</h2>'
        + "".join(parts)
        + "</section>"
    )
