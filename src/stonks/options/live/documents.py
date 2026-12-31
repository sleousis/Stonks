"""Key information documents for option buys (REQ-LEAD-OPT-4).

An EU or UK retail client may buy a packaged product only when a key
information document exists for it (PRIIPs and its UK successor). Listed
options count, so before an order that opens a position by **buying** an
option goes out for a retail account in those regions, Stonks must know of
a document for that underlying:

- the trader records it after looking at the broker (``option_documents``,
  one row per answer, the newest one counts);
- a broker that refuses an order for want of a document is remembered: the
  refusal stands in the order ledger, so the next day's order is not sent
  either, until the trader records a newer answer.

Selling an option to open and every closing order pass. A professional
client and a US account pass. An account with no account profile is
refused like every other opening order there. This follows the brokers'
published practice and is not legal advice.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from stonks.accounts.audit import AuditLog
from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.core.options import is_option_id, parse_contract_id
from stonks.store.state import SqliteState

TABLE = "option_documents"
#: How brokers word a refusal for want of a document.
_REFUSAL = re.compile(r"key information document|\bKIDs?\b|\bPRIIPS?\b", re.IGNORECASE)

DocumentStatus = Literal["known", "missing", "refused", "unknown"]


@dataclass(frozen=True)
class DocumentAnswer:
    """What is known for buying options on ``underlying``. ``refused``: the
    broker turned an order down for want of a document."""

    underlying: str
    status: DocumentStatus
    note: str | None = None
    at: str | None = None
    by: str | None = None

    @property
    def known(self) -> bool:
        return self.status == "known"


def documents_enabled(state: SqliteState) -> bool:
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [TABLE])
    return bool(rows)


def names_missing_document(text: str | None) -> bool:
    """A broker's refusal that asks for a key information document."""
    return bool(text) and _REFUSAL.search(str(text)) is not None


def record_document(
    state: SqliteState,
    portfolio_id: str,
    underlying: str,
    *,
    known: bool,
    note: str,
    actor: str,
    clock: Clock = SYSTEM_CLOCK,
) -> DocumentAnswer:
    """Keep the trader's answer: a document is there (``known``) or not."""
    from stonks.options.live.strategy_runs import clean_underlyings

    (name,) = clean_underlyings([underlying])
    if not note.strip():
        raise ValueError("say where the document is, or why there is none")
    with state.transaction():
        state.execute(
            f"INSERT INTO {TABLE} (portfolio_id, underlying, known, note, recorded_at,"
            " recorded_by) VALUES (?, ?, ?, ?, ?, ?)",
            [portfolio_id, name, int(known), note.strip(), iso_now(clock), actor],
        )
        AuditLog(state).record(
            actor,
            "options.document_recorded",
            "portfolio",
            portfolio_id,
            portfolio_id=portfolio_id,
            details={"underlying": name, "known": known, "note": note.strip()},
        )
    return document_answer(state, portfolio_id, name)


def _refusals(state: SqliteState, portfolio_id: str) -> dict[str, Any]:
    """The newest refused option buy per underlying that names a document."""
    rows = state.sql(
        "SELECT ticker, status_reason, updated_at FROM orders WHERE portfolio_id = ?"
        " AND status = 'rejected' AND side = 'buy' AND status_reason IS NOT NULL"
        " AND ticker LIKE '%:%:%:%' ORDER BY updated_at",
        [portfolio_id],
    )
    out: dict[str, Any] = {}
    for r in rows:
        if is_option_id(r["ticker"]) and names_missing_document(r["status_reason"]):
            out[parse_contract_id(r["ticker"]).underlying] = r
    return out


def document_answers(state: SqliteState, portfolio_id: str) -> list[DocumentAnswer]:
    """The newest answer per underlying, by name."""
    if not documents_enabled(state):
        return []
    found: dict[str, DocumentAnswer] = {}
    for r in state.sql(f"SELECT * FROM {TABLE} WHERE portfolio_id = ? ORDER BY id", [portfolio_id]):
        found[r["underlying"]] = DocumentAnswer(
            r["underlying"],
            "known" if r["known"] else "missing",
            r["note"],
            r["recorded_at"],
            r["recorded_by"],
        )
    for name, row in _refusals(state, portfolio_id).items():
        mine = found.get(name)
        if mine is None or str(mine.at) < str(row["updated_at"]):
            found[name] = DocumentAnswer(
                name, "refused", row["status_reason"], row["updated_at"], "broker"
            )
    return [found[k] for k in sorted(found)]


def document_answer(state: SqliteState, portfolio_id: str, underlying: str) -> DocumentAnswer:
    for answer in document_answers(state, portfolio_id):
        if answer.underlying == underlying:
            return answer
    return DocumentAnswer(underlying, "unknown")


def document_needed(state: SqliteState, portfolio_id: str) -> bool | None:
    """Whether option buys need a document in this portfolio (``None``: no
    account profile, so nobody can say)."""
    from stonks.accounts.rules.profiles import get_profile

    profile = get_profile(state, portfolio_id)
    if profile is None:
        return None
    from stonks.core.jurisdictions import rules_region

    return rules_region(profile.jurisdiction) != "us" and profile.client_class != "professional"


def buy_refusal(state: SqliteState, portfolio_id: str, underlyings: Sequence[str]) -> str | None:
    """Why an order that opens by buying options on ``underlyings`` may not
    go out, or ``None``."""
    needed = document_needed(state, portfolio_id)
    if needed is False or not underlyings:
        return None
    if needed is None:
        return "the portfolio has no account profile, so nobody can say what its account may buy"
    for name in sorted(set(underlyings)):
        answer = document_answer(state, portfolio_id, name)
        if answer.known:
            continue
        if answer.status == "refused":
            return (
                f"the broker refused to sell options on {name} to this account without a key"
                " information document"
            )
        if answer.status == "missing":
            return f"you recorded that options on {name} have no key information document"
        return (
            f"no key information document is known for options on {name}, and a retail client"
            " in the EU or the UK may not buy them without one"
        )
    return None
