"""The monthly check of the built-in ideas (REQ-LEAD-IDEA-3).

Each idea with a stored result is run again on current data: a window as
long as the stored one, ending the day before the lockbox (or yesterday
when the lockbox is off). :func:`compare` says in words what moved beyond
the verify tolerance (``[lab.verify] tolerance``). Each check is one row
of ``idea_checks`` (state migration 144), and the newest row of an idea is
what its entry shows. ``app.ideas_recheck`` runs the checks.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from stonks.ideas.results import IdeaResult, Standing, held_up
from stonks.lab.survival.base import TEST_LABELS

#: How often an idea is checked again, in days.
RECHECK_EVERY_DAYS = 30


@dataclass(frozen=True)
class IdeaCheck:
    """One check of one idea."""

    idea_id: str
    checked_at: datetime
    #: How it stands after the check. When the check could not run, how it
    #: stood on its stored result.
    state: Standing
    tolerance: float
    window_start: date | None = None
    window_end: date | None = None
    run_id: str | None = None
    #: A figure or a test moved beyond the tolerance.
    moved: bool = False
    #: What changed, in words, the standing first.
    changes: list[str] = field(default_factory=list[str])
    #: A plain sentence when the check could not run.
    error: str | None = None

    @property
    def checked_on(self) -> date:
        return self.checked_at.date()


def recheck_window(
    stored: IdeaResult, *, today: date, lockbox_start: date | None
) -> tuple[date, date]:
    """The stored window's length, ending yesterday or before the lockbox."""
    end = today - timedelta(days=1)
    if lockbox_start is not None:
        end = min(end, lockbox_start - timedelta(days=1))
    return end - (stored.end - stored.start), end


def is_due(last_checked: date | None, today: date, *, every_days: int) -> bool:
    """Whether an idea last checked on ``last_checked`` is checked again."""
    return last_checked is None or (today - last_checked).days >= every_days


#: Words in a figure's name that make it a result on the scale of the
#: tolerance: Sharpe ratios, probabilities, yearly returns and falls.
_RESULT_WORDS = frozenset({"sharpe", "cagr", "drawdown", "dd", "dsr", "psr0", "pbo", "wfe", "p"})
#: ... unless one of these says it is an error band or one of many paths.
_DETAIL_WORDS = frozenset({"se", "std", "ci", "path"})


def is_result(name: str) -> bool:
    """Whether a test's figure says how the idea did. A count (trials, bars,
    trades), an amount of money, an error band or one fold of many moves
    with every month of data and every check, and says nothing."""
    words = set(name.split("_"))
    return (
        bool(words & _RESULT_WORDS)
        and not words & _DETAIL_WORDS
        and not name.startswith(("n_", "fold"))
    )


def compare(stored: IdeaResult, current: IdeaResult, *, tolerance: float) -> list[str]:
    """What changed from ``stored`` to ``current`` in words: the standing,
    then each test that now passes or fails, then each result of a test
    (:func:`is_result`) that moved by more than ``tolerance``. Empty when
    nothing moved."""
    out: list[str] = []
    before, now = held_up(stored), held_up(current)
    if before and not now:
        out.append("It held up before and did not hold up now.")
    elif now and not before:
        out.append("It did not hold up before and held up now.")
    old = {t.test_id: t for t in stored.tests}
    for test in current.tests:
        label = _label(test.test_id)
        was = old.get(test.test_id)
        if was is None:
            out.append(f"{label} is a new test.")
            continue
        judged = not test.not_needed and not was.not_needed
        if judged and test.passed != was.passed:
            out.append(f"{label} now {'passes' if test.passed else 'fails'}.")
        for name in sorted(n for n in set(was.metrics) & set(test.metrics) if is_result(n)):
            a, b = was.metrics[name], test.metrics[name]
            if a is None or b is None:  # not a finite figure: nothing to compare
                continue
            if abs(b - a) > tolerance:
                out.append(f"{label}: {name} moved from {a:.2f} to {b:.2f}.")
    gone = sorted(set(old) - {t.test_id for t in current.tests})
    out.extend(f"{_label(t)} did not run." for t in gone)
    return out


def _label(test_id: str) -> str:
    return TEST_LABELS.get(test_id) or test_id.replace("_", " ").capitalize()


def record_check(state: Any, check: IdeaCheck) -> None:
    """Store ``check`` as a new row."""
    state.execute(
        "INSERT INTO idea_checks (idea_id, checked_at, window_start, window_end, run_id,"
        " state, moved, changes, tolerance, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            check.idea_id,
            check.checked_at.isoformat(timespec="seconds"),
            check.window_start.isoformat() if check.window_start else None,
            check.window_end.isoformat() if check.window_end else None,
            check.run_id,
            check.state,
            int(check.moved),
            json.dumps(check.changes),
            check.tolerance,
            check.error,
        ],
    )


def latest_checks(state: Any, *, ran_only: bool = False) -> dict[str, IdeaCheck]:
    """The newest check of each idea. ``ran_only`` skips checks that could
    not run, so a failed one is tried again at the next run."""
    where = " WHERE error IS NULL" if ran_only else ""
    rows = state.sql(f"SELECT * FROM idea_checks{where} ORDER BY checked_at, id")
    out: dict[str, IdeaCheck] = {}
    for r in rows:
        out[r["idea_id"]] = IdeaCheck(
            idea_id=r["idea_id"],
            checked_at=datetime.fromisoformat(r["checked_at"]),
            state=r["state"],
            tolerance=float(r["tolerance"]),
            window_start=date.fromisoformat(r["window_start"]) if r["window_start"] else None,
            window_end=date.fromisoformat(r["window_end"]) if r["window_end"] else None,
            run_id=r["run_id"],
            moved=bool(r["moved"]),
            changes=list(json.loads(r["changes"] or "[]")),
            error=r["error"],
        )
    return out
