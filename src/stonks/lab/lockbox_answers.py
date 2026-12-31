"""The lockbox answers on record, one writer and one reader of
``lab_lockbox_answers`` (REQ-LEAD-LIB-2).

An answer belongs to a set of rules, not to a person or a strategy id:
:func:`rules_key` is the same for a rule strategy, its copies and the same
rules typed again, and for one class with one set of parameters. The first
answer that says something counts, because opening the kept back months
again and again until they please is one more way to be fooled (P7).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import date
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.insights.lockbox import LockboxAnswer
from stonks.store.state import SqliteState
from stonks.strategies.rules.meaning import rule_inside

__all__ = ["code_key", "first_answer", "keep_answer", "rules_key"]


def rules_key(strategy: Any) -> str:
    """What the instance ``strategy`` trades with its settings."""
    rule = rule_inside(strategy)
    if rule is not None:
        return f"rule:{rule.meaning}:{rule.wrapped}"
    cls = type(strategy)
    return code_key(f"{cls.__module__}:{cls.__name__}", getattr(strategy, "params", None) or {})


def code_key(class_path: str, params: Mapping[str, Any]) -> str:
    """The key of a strategy that runs no rule. ``params`` are all of its
    settings, as the registry keeps them."""
    body = json.dumps(dict(params), sort_keys=True, default=str)
    digest = hashlib.sha256(f"{class_path}|{body}".encode()).hexdigest()
    return f"code:{digest[:32]}"


def keep_answer(
    state: SqliteState,
    key: str,
    answer: LockboxAnswer,
    *,
    run_id: str,
    lockbox_start: date,
    window_end: date,
    clock: Clock = SYSTEM_CLOCK,
) -> None:
    state.execute(
        "INSERT INTO lab_lockbox_answers (rules_key, run_id, lockbox_start, window_end, answer,"
        " sessions, reason, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            key,
            run_id,
            lockbox_start.isoformat(),
            window_end.isoformat(),
            answer.answer,
            answer.sessions,
            answer.reason,
            clock.now().isoformat(timespec="seconds"),
        ],
    )


def first_answer(state: SqliteState, key: str, *, since: str | None = None) -> LockboxAnswer | None:
    """The first answer for ``key`` that says worse or same, else the last
    one that could not tell, ``None`` without any. ``since`` (an ISO time)
    leaves out answers from before a refit."""
    rows = state.sql(
        "SELECT answer, sessions, reason FROM lab_lockbox_answers"
        " WHERE rules_key = ? AND created_at >= ?"
        " ORDER BY answer = 'too_little', CASE answer WHEN 'too_little' THEN -id ELSE id END"
        " LIMIT 1",
        [key, since or ""],
    )
    if not rows:
        return None
    return LockboxAnswer(rows[0]["answer"], int(rows[0]["sessions"]), str(rows[0]["reason"]))
