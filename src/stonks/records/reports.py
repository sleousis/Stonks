"""The reports of a record after 20, 60, 120 and 252 sessions
(REQ-LEAD-PROOF-2).

What each report needs is fixed when the record is declared and sealed
with the declaration, so nobody can move the goal later:

- **when**: ``reports_after_sessions``;
- **the quit rule**: the drop from a peak at which the trader said they
  would stop. The trader writes it, else it is the tightest quit limit of
  the declared strategies' own tests (P38, :func:`quit_limit`);
- **the expectation**: the return range and worst drop the tests give for
  the declared strategies, or the one frozen at the move to real money
  (REQ-LEAD-GAP-5) when that came first.

After the trading run seals a session, each due report is written once from
the first N sealed sessions and is never changed. It says one of:

- **stop**: the record's drop reached the quit rule;
- **watch**: it is below what its test suggested, by the one shared rule
  (:func:`stonks.insights.track.track_verdict`);
- **keep**: neither. It also says when it is too early to tell.

A report advises. It never trades, halts or changes a stage.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from typing import TYPE_CHECKING, Any, Literal

from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.insights.track import over_sessions, proof, track_verdict
from stonks.records.ledger import session_return
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.records.seal import Record

#: Sessions after which a record gets a report.
REPORT_SESSIONS = (20, 60, 120, 252)
#: Sessions before the shared phrase compares anything (``[golive] min_days``).
DEFAULT_MIN_SESSIONS = 63

Decision = Literal["keep", "watch", "stop"]


@dataclass(frozen=True)
class RecordReport:
    """One written report. Returns and drops are fractions, drops positive."""

    after_sessions: int
    #: The last session it covers.
    session: str
    decision: Decision
    reason: str
    result: float | None
    worst_drop: float | None
    #: The yearly return range of the tests, carried over these sessions.
    expected_low: float | None
    expected_high: float | None
    expected_worst_drop: float | None
    #: The drop at which the trader said they would stop.
    stop_at_drop: float | None
    #: Sessions with no return to count.
    missing: int
    proof_sessions: int
    proof_needed: int | None
    created_at: str = ""


# ---- fixed at the declaration ----------------------------------------------------------


def fixed_rules(
    state: SqliteState,
    portfolio_id: str,
    start_date: date,
    versions: Mapping[str, str],
    rules: Mapping[str, Any],
) -> dict[str, Any]:
    """The declared rules with the reports' dates, quit rule and
    expectation filled in. What the trader wrote stays."""
    from stonks.records.seal import RecordError

    out = dict(rules)
    out["reports_after_sessions"] = list(REPORT_SESSIONS)
    written = out.get("quit_rule")
    if written is None:
        out["quit_rule"] = _tested_quit_rule(state, versions)
    else:
        drop = written.get("stop_at_drop") if isinstance(written, Mapping) else None
        if isinstance(drop, bool) or not isinstance(drop, int | float) or not 0 < drop < 1:
            raise RecordError("the quit rule needs a drop between 0 and 1, such as 0.2 for 20%")
        out["quit_rule"] = {"stop_at_drop": float(drop), "from": "the trader"}
    out["expectation"] = _expectation(state, portfolio_id, start_date, versions)
    return out


def _tested_quit_rule(state: SqliteState, versions: Mapping[str, str]) -> dict[str, Any]:
    """The tightest quit limit the strategies' tests give."""
    from stonks.production.quit_rule import QuitRuleSettings, latest_metrics, quit_limit

    limits = [
        found[0]
        for sid in sorted(versions)
        if (found := quit_limit(latest_metrics(state, sid), QuitRuleSettings())) is not None
    ]
    if not limits:
        return {"stop_at_drop": None, "from": "no test gives a drop"}
    return {"stop_at_drop": min(limits), "from": "the tests"}


def _expectation(
    state: SqliteState, portfolio_id: str, start_date: date, versions: Mapping[str, str]
) -> dict[str, Any]:
    from stonks.core.protocols import SurvivalReport
    from stonks.production.live.expectation import (
        ExpectedStrategy,
        build_expectation,
        frozen_expectations,
    )
    from stonks.production.quit_rule import latest_metrics

    frozen = frozen_expectations(state, portfolio_id)
    if frozen:
        e, source = frozen[0], "frozen at the move to real money"
    else:
        weights = {
            r["strategy_id"]: float(r["weight"])
            for r in state.sql(
                "SELECT strategy_id, weight FROM subscriptions WHERE portfolio_id = ?",
                [portfolio_id],
            )
        }
        strategies = [
            (
                ExpectedStrategy(strategy_id=sid, weight=weights.get(sid) or 1.0, mode="declared"),
                [
                    SurvivalReport(test_id=test_id, passed=True, metrics=metrics)
                    for test_id, metrics in latest_metrics(state, sid).items()
                ],
            )
            for sid in sorted(versions)
        ]
        e, source = build_expectation(portfolio_id, start_date, strategies, {}), "the tests"
    return {
        "yearly_return_low": e.yearly_return_low,
        "yearly_return_high": e.yearly_return_high,
        "worst_drop": e.worst_drop,
        "from": source,
    }


# ---- written after the sessions ----------------------------------------------------------


def _drop(returns: Sequence[float]) -> float | None:
    if not returns:
        return None
    level = peak = 1.0
    worst = 0.0
    for r in returns:
        level *= 1.0 + r
        peak = max(peak, level)
        worst = max(worst, 1.0 - level / peak if peak > 0 else 1.0)
    return worst


def decide(
    *,
    sessions: int,
    result: float | None,
    worst_drop: float | None,
    expected_low: float | None,
    expected_worst_drop: float | None,
    stop_at_drop: float | None,
    min_sessions: int = DEFAULT_MIN_SESSIONS,
) -> tuple[Decision, str]:
    """Keep, watch or stop, and why in one sentence. ``expected_low`` is
    the yearly figure of the tests."""
    if stop_at_drop is not None and worst_drop is not None and worst_drop >= stop_at_drop:
        return "stop", (
            f"It fell {worst_drop:.1%} from its peak. The quit rule written before the start"
            f" says stop at {stop_at_drop:.1%}."
        )
    verdict = track_verdict(
        sessions=sessions,
        min_sessions=min_sessions,
        result=result,
        expected_low=expected_low,
        worst_drop=worst_drop,
        expected_worst_drop=expected_worst_drop,
    )
    reason = f"{verdict.words}: {verdict.reason}."
    if stop_at_drop is None:
        reason += " No quit rule was written before the start."
    return ("watch" if verdict.phrase == "below_test" else "keep"), reason


def build_report(
    after: int,
    facts: Sequence[Mapping[str, Any]],
    rules: Mapping[str, Any],
    *,
    min_sessions: int = DEFAULT_MIN_SESSIONS,
) -> RecordReport:
    """The report over the first ``after`` sealed sessions."""
    covered = facts[:after]
    all_returns = [session_return(f) for f in covered]
    returns = [r for r in all_returns if r is not None]
    result = math.prod(1.0 + r for r in returns) - 1.0 if returns else None
    drop = _drop(returns)
    expected = rules.get("expectation") or {}
    low, high = expected.get("yearly_return_low"), expected.get("yearly_return_high")
    stop_at = (rules.get("quit_rule") or {}).get("stop_at_drop")
    decision, reason = decide(
        sessions=len(returns),
        result=result,
        worst_drop=drop,
        expected_low=low,
        expected_worst_drop=expected.get("worst_drop"),
        stop_at_drop=stop_at,
        min_sessions=min_sessions,
    )
    found = proof(returns)
    return RecordReport(
        after_sessions=after,
        session=str(covered[-1]["session"]),
        decision=decision,
        reason=reason,
        result=result,
        worst_drop=drop,
        expected_low=None if low is None else over_sessions(low, len(returns)),
        expected_high=None if high is None else over_sessions(high, len(returns)),
        expected_worst_drop=expected.get("worst_drop"),
        stop_at_drop=stop_at,
        missing=len(all_returns) - len(returns),
        proof_sessions=found.sessions,
        proof_needed=found.needed,
    )


def write_due_reports(
    state: SqliteState,
    record: Record,
    *,
    min_sessions: int = DEFAULT_MIN_SESSIONS,
    clock: Clock = SYSTEM_CLOCK,
) -> list[RecordReport]:
    """Write each report the record has reached and does not have yet."""
    from stonks.records.seal import effective_facts, list_entries

    due = [int(n) for n in record.rules.get("reports_after_sessions") or ()]
    done = {r.after_sessions for r in record_reports(state, record.id)}
    if not set(due) - done:
        return []
    facts = effective_facts(list_entries(state, record.id))
    ordered = [facts[k] for k in sorted(facts)]
    out: list[RecordReport] = []
    for after in sorted(set(due) - done):
        if len(ordered) < after:
            break
        report = build_report(after, ordered, record.rules, min_sessions=min_sessions)
        now = iso_now(clock)
        state.execute(
            "INSERT INTO record_reports (record_id, after_sessions, session, decision,"
            " report_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            [
                record.id,
                after,
                report.session,
                report.decision,
                json.dumps(asdict(report), sort_keys=True),
                now,
            ],
        )
        out.append(report)
    return out


def record_reports(state: SqliteState, record_id: str) -> list[RecordReport]:
    """Every report written for the record, first to last."""
    rows = state.sql(
        "SELECT report_json, created_at FROM record_reports WHERE record_id = ?"
        " ORDER BY after_sessions",
        [record_id],
    )
    return [
        RecordReport(**{**json.loads(r["report_json"]), "created_at": r["created_at"]})
        for r in rows
    ]
