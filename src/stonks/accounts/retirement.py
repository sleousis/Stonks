"""What happens to a stopped strategy's positions (REQ-STRAT-XA-2, owner
decision STRAT10).

When a strategy retires or goes back to On trial, every portfolio owner whose book holds its
positions (its latest ``position_attribution`` rows there) is asked one
question: **exit** (sell them at the next run) or **keep** (hold them; the
strategy trades them no more and the owner sells by hand when they like).
Until the owner answers, the tick holds the positions: no exit and no new
orders on those tickers (``production.tick``). One reminder goes out after
:data:`REMIND_AFTER_DAYS` days (the ``retirement_reminders`` tick hook).
Every question and answer is in ``audit_log``.

A retired strategy with no question on record (retired before this
existed, or straight through the registry) exits as before (BE-18). One
back On trial with no question is left to its own rules.

:func:`stopped_follows` is what the tick and the submit step read: the
follows with a question standing. "Exit" is the one thing that still trades
for such a follow, and it only sells, at a broker too, where the status
change paused the follow.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from stonks.accounts.audit import AuditLog, iso_now
from stonks.accounts.models import AccountsError, NotFound
from stonks.accounts.paper import paper_account_id
from stonks.accounts.scope import Scope
from stonks.logging import get_logger
from stonks.store.state import SqliteState

__all__ = [
    "REMIND_AFTER_DAYS",
    "ChoiceState",
    "RetirementChoice",
    "RetirementChoiceKind",
    "answer_choice",
    "ask_retirement_choices",
    "choice_for",
    "choice_for_subscription",
    "kept_strategies",
    "open_choices",
    "send_reminders",
    "stopped_follows",
]

_log = get_logger("stonks.accounts.retirement")

#: Days after the question that the one reminder goes out.
REMIND_AFTER_DAYS = 3
SYSTEM_ACTOR = "service:system"

RetirementChoiceKind = Literal["exit", "keep"]
#: What the tick reads for a (portfolio, strategy): no question, an open
#: one, or the answer.
ChoiceState = Literal["open", "exit", "keep"]

Publish = Callable[[Any], Any]


@dataclass(frozen=True)
class RetirementChoice:
    id: str
    strategy_id: str
    portfolio_id: str
    subscription_id: str | None
    owner_id: str
    tickers: tuple[str, ...]
    asked_at: str
    reminded_at: str | None
    choice: RetirementChoiceKind | None
    answered_at: str | None
    answered_by: str | None

    @classmethod
    def from_row(cls, row: Any) -> RetirementChoice:
        return cls(
            id=row["id"],
            strategy_id=row["strategy_id"],
            portfolio_id=row["portfolio_id"],
            subscription_id=row["subscription_id"],
            owner_id=row["owner_id"],
            tickers=tuple(json.loads(row["tickers_json"] or "[]")),
            asked_at=row["asked_at"],
            reminded_at=row["reminded_at"],
            choice=row["choice"],
            answered_at=row["answered_at"],
            answered_by=row["answered_by"],
        )


def _held(state: SqliteState, strategy_id: str) -> dict[str, tuple[str, str, list[str]]]:
    """Per portfolio a follow of ``strategy_id`` holds positions in:
    ``(subscription id, owner id, tickers)`` from the latest attribution."""
    subs = state.sql(
        "SELECT s.id, s.portfolio_id, p.owner_id FROM subscriptions s"
        " JOIN portfolios p ON p.id = s.portfolio_id"
        " WHERE s.strategy_id = ? AND s.enabled = 1 AND s.portfolio_id IS NOT NULL"
        " ORDER BY s.created_at, s.id",
        [strategy_id],
    )
    out: dict[str, tuple[str, str, list[str]]] = {}
    for sub in subs:
        pf = sub["portfolio_id"]
        if pf in out:
            continue
        tickers: set[str] = set()
        # a paper follow of a broker portfolio trades its paper account
        for book in (pf, paper_account_id(pf)):
            rows = state.sql(
                "SELECT ticker FROM position_attribution WHERE portfolio_id = ?"
                " AND strategy_id = ? AND as_of = (SELECT MAX(as_of) FROM position_attribution"
                "  WHERE portfolio_id = ? AND strategy_id = ?) AND ABS(quantity) > 1e-9",
                [book, strategy_id, book, strategy_id],
            )
            tickers |= {r["ticker"] for r in rows} | _filled_since(state, book, strategy_id)
        if tickers:
            out[pf] = (sub["id"], sub["owner_id"], sorted(tickers))
    return out


def _filled_since(state: SqliteState, portfolio_id: str, strategy_id: str) -> set[str]:
    """What ``strategy_id`` opened in this book after its last run wrote the
    attribution: a ticket fills in the submit window, hours later."""
    rows = state.sql(
        "SELECT f.ticker FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
        " WHERE f.portfolio_id = ? AND o.strategy_id = ? AND julianday(f.filled_at) >"
        " COALESCE((SELECT MAX(julianday(a.created_at)) FROM position_attribution a"
        "  WHERE a.portfolio_id = ?), 0)"
        " GROUP BY f.ticker"
        " HAVING ABS(SUM(CASE o.side WHEN 'buy' THEN f.quantity ELSE -f.quantity END)) > 1e-9",
        [portfolio_id, strategy_id, portfolio_id],
    )
    return {str(r["ticker"]) for r in rows}


def ask_retirement_choices(
    state: SqliteState, strategy_id: str, *, publish: Publish | None = None
) -> list[RetirementChoice]:
    """Open one question per portfolio that holds ``strategy_id``'s
    positions and has none open, and notify its owner. Returns the new
    questions."""
    asked: list[RetirementChoice] = []
    audit = AuditLog(state)
    for portfolio_id, (sub_id, owner_id, tickers) in _held(state, strategy_id).items():
        if choice_for(state, portfolio_id, strategy_id) == "open":
            continue
        choice_id = f"rc_{uuid.uuid4().hex[:12]}"
        now = iso_now()
        with state.transaction():
            state.execute(
                "INSERT INTO retirement_choices (id, strategy_id, portfolio_id, subscription_id,"
                " owner_id, tickers_json, asked_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [choice_id, strategy_id, portfolio_id, sub_id, owner_id, json.dumps(tickers), now],
            )
            audit.record(
                SYSTEM_ACTOR,
                "retirement_choice.ask",
                "retirement_choice",
                choice_id,
                portfolio_id=portfolio_id,
                details={"strategy_id": strategy_id, "tickers": tickers},
            )
        choice = _get(state, choice_id)
        _notify(state, choice, reminder=False, publish=publish)
        asked.append(choice)
    return asked


#: A question still stands while its strategy is not approved. Approving it
#: again answers it: the strategy trades its own positions.
_STANDS = (
    " AND NOT EXISTS (SELECT 1 FROM strategies st WHERE st.id = strategy_id"
    " AND st.status = 'active')"
)


def stopped_follows(state: SqliteState, portfolio_id: str | None = None) -> dict[str, ChoiceState]:
    """``{subscription id: open, exit or keep}`` for every running follow
    (of one portfolio, or all) whose strategy left ``active`` and whose owner
    was asked about its positions. An answer counts only for the latest time
    the strategy stopped, and not for a follow the owner started over on
    paper since: that is a new trial. At a broker an "exit" counts only
    while its owner may trade: the live books of a viewer or a deputy send
    nothing."""
    rows = state.sql(
        "SELECT s.id, r.choice FROM subscriptions s"
        " JOIN strategies st ON st.id = s.strategy_id AND st.status <> 'active'"
        " JOIN retirement_choices r ON r.rowid = (SELECT q.rowid FROM retirement_choices q"
        "  WHERE q.subscription_id = s.id ORDER BY q.asked_at DESC, q.rowid DESC LIMIT 1)"
        " WHERE s.enabled = 1 AND s.mode <> 'notify' AND (? IS NULL OR s.portfolio_id = ?)"
        " AND (r.choice IS NULL OR ("
        "  unixepoch(r.answered_at) >= COALESCE((SELECT MAX(unixepoch(c.created_at))"
        "   FROM status_changes c WHERE c.strategy_id = s.strategy_id"
        "   AND c.kind = 'status' AND c.from_status = 'active'), 0)"
        "  AND (s.mode <> 'paper'"
        "   OR unixepoch(r.answered_at) >= COALESCE(unixepoch(s.paper_since), 0))))"
        " AND (r.choice IS NOT 'exit' OR s.mode = 'paper' OR EXISTS (SELECT 1 FROM users u"
        "  WHERE u.id = s.user_id AND u.role <> 'viewer'))",
        [portfolio_id, portfolio_id],
    )
    return {str(r["id"]): r["choice"] or "open" for r in rows}


def kept_strategies(state: SqliteState, portfolio_id: str) -> set[str]:
    """Strategies whose owner chose to keep what they hold in
    ``portfolio_id``: none of their orders goes out, not even a sale."""
    ids = [i for i, c in stopped_follows(state, portfolio_id).items() if c == "keep"]
    if not ids:
        return set()
    marks = ",".join("?" for _ in ids)
    rows = state.sql(f"SELECT strategy_id FROM subscriptions WHERE id IN ({marks})", ids)
    return {str(r["strategy_id"]) for r in rows}


def open_choices(state: SqliteState, scope: Scope) -> list[RetirementChoice]:
    """The questions waiting for ``scope``'s answer, oldest first."""
    rows = state.sql(
        "SELECT * FROM retirement_choices WHERE owner_id = ? AND choice IS NULL"
        + _STANDS
        + " ORDER BY asked_at, id",
        [scope.user_id],
    )
    return [RetirementChoice.from_row(r) for r in rows]


def answer_choice(
    state: SqliteState, scope: Scope, choice_id: str, choice: RetirementChoiceKind
) -> RetirementChoice:
    """Record the owner's answer. Only the portfolio's owner may answer
    (anyone else gets ``NotFound``), and only once."""
    if choice not in ("exit", "keep"):
        raise AccountsError(f"choice must be exit or keep, got {choice!r}")
    row = state.sql("SELECT * FROM retirement_choices WHERE id = ?", [choice_id])
    if not row or row[0]["owner_id"] != scope.user_id:
        raise NotFound(f"no question {choice_id!r}")
    if row[0]["choice"] is not None:
        raise AccountsError(f"this question was answered: {row[0]['choice']}")
    now = iso_now()
    with state.transaction():
        state.execute(
            "UPDATE retirement_choices SET choice = ?, answered_at = ?, answered_by = ?"
            " WHERE id = ? AND choice IS NULL",
            [choice, now, scope.actor, choice_id],
        )
        AuditLog(state).record(
            scope.actor,
            "retirement_choice.answer",
            "retirement_choice",
            choice_id,
            portfolio_id=row[0]["portfolio_id"],
            details={"strategy_id": row[0]["strategy_id"], "choice": choice},
        )
    _log.info("retirement_choice.answered", choice_id=choice_id, choice=choice)
    return _get(state, choice_id)


def choice_for(state: SqliteState, portfolio_id: str, strategy_id: str) -> ChoiceState | None:
    """The latest question's state for this book and strategy, or ``None``
    when none was asked."""
    rows = state.sql(
        "SELECT choice FROM retirement_choices WHERE portfolio_id = ? AND strategy_id = ?"
        " ORDER BY asked_at DESC, rowid DESC LIMIT 1",
        [portfolio_id, strategy_id],
    )
    if not rows:
        return None
    return rows[0]["choice"] or "open"


def choice_for_subscription(state: SqliteState, subscription_id: str) -> ChoiceState | None:
    """:func:`choice_for` by the follow that held the positions (the tick
    knows the follow, and a paper follow trades another book id)."""
    rows = state.sql(
        "SELECT choice FROM retirement_choices WHERE subscription_id = ?"
        " ORDER BY asked_at DESC, rowid DESC LIMIT 1",
        [subscription_id],
    )
    if not rows:
        return None
    return rows[0]["choice"] or "open"


def send_reminders(state: SqliteState, today: date, *, publish: Publish | None = None) -> list[str]:
    """Remind each owner once whose question is open for
    :data:`REMIND_AFTER_DAYS` days or more. Returns the ids reminded."""
    rows = state.sql(
        "SELECT * FROM retirement_choices WHERE choice IS NULL AND reminded_at IS NULL"
        + _STANDS
        + " ORDER BY asked_at, id"
    )
    reminded: list[str] = []
    for row in rows:
        asked = date.fromisoformat(str(row["asked_at"])[:10])
        if (today - asked).days < REMIND_AFTER_DAYS:
            continue
        state.execute(
            "UPDATE retirement_choices SET reminded_at = ? WHERE id = ? AND reminded_at IS NULL",
            [iso_now(), row["id"]],
        )
        _notify(state, RetirementChoice.from_row(row), reminder=True, publish=publish)
        reminded.append(row["id"])
    return reminded


def _get(state: SqliteState, choice_id: str) -> RetirementChoice:
    return RetirementChoice.from_row(
        state.sql("SELECT * FROM retirement_choices WHERE id = ?", [choice_id])[0]
    )


def _notify(
    state: SqliteState, choice: RetirementChoice, *, reminder: bool, publish: Publish | None
) -> None:
    from stonks.notify.events import Audience, Event, name_some
    from stonks.notify.router import configured_router

    held = name_some(choice.tickers)
    event = Event(
        category="order",
        level="warning",
        title=(
            f"Reminder: {choice.strategy_id} stopped, its positions wait for you"
            if reminder
            else f"{choice.strategy_id} stopped: what about its positions?"
        ),
        body=(
            f"It holds {held} in your portfolio. Sell them at the next run, or keep them. "
            "They are held until you choose."
        ),
        audience=Audience.users(choice.owner_id),
        dedupe_key=f"retirement_choice:{choice.id}:{'reminder' if reminder else 'ask'}",
        deep_link="/",
        strategy_id=choice.strategy_id,
        portfolio_id=choice.portfolio_id,
    )
    try:
        (publish or configured_router(state).publish)(event)
    except Exception as exc:  # a failed alert never blocks the question
        _log.error("retirement_choice.notify_failed", choice_id=choice.id, error=str(exc))
