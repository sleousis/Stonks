"""The real-money record of one portfolio, as the console and the reports
read it (docs/requirements/lead.md, Gap 1).

One view holds everything the record's chart and its words need:

- the stored sessions (REQ-LEAD-GAP-1), as growth of 1 for each line from
  the same start: the portfolio's own result, its model book and the
  replayed backtest, with the test's range around them (REQ-LEAD-GAP-2);
- the total gap in one sentence, and each month's gap split by cause
  (REQ-LEAD-GAP-10);
- one phrase by the shared rule (REQ-LEAD-GAP-3,
  :func:`stonks.insights.track.track_verdict`);
- the sessions covered and needed for proof (REQ-LEAD-GAP-4);
- the frozen expectation the result is shown next to (REQ-LEAD-GAP-5);
- the events, each with its date and reason (REQ-LEAD-GAP-6).

A portfolio that never traded real money but follows a strategy on paper
gets the same view of its paper result (``money = "paper"``,
:mod:`stonks.production.live.paper_record`). The two are never joined.

A missing return leaves a gap in its line and keeps its reason. It is
never drawn as zero.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

from stonks.app.serialize import UtcText
from stonks.core.progress import counted
from stonks.insights.return_gap import PARTS, Part, month_gaps
from stonks.insights.track import (
    PHRASE_WORDS,
    TrackPhrase,
    over_sessions,
    proof,
    track_verdict,
)
from stonks.production.live.expectation import Expectation, frozen_expectations
from stonks.production.live.gap_sessions import gap_days
from stonks.production.live.paper_record import paper_expectation, paper_series
from stonks.production.live.record import RecordDay, first_live_day, record_series
from stonks.production.live.record_events import EventKind, RecordEvent, record_events
from stonks.store.state import SqliteState

#: Sessions a record needs before its phrase compares anything: the
#: approval check's own floor (``[golive] min_days``).
DEFAULT_MIN_SESSIONS = 63


class RecordPointView(BaseModel):
    day: date
    #: Growth of 1 from the first live day; null where the line has no value.
    live: float | None = None
    model: float | None = None
    replay: float | None = None
    #: The test's range carried over the sessions so far.
    test_low: float | None = None
    test_high: float | None = None
    #: Why a return of this session is missing (never drawn as zero).
    live_missing: str | None = None
    model_missing: str | None = None
    replay_missing: str | None = None


class RecordEventView(BaseModel):
    day: date
    kind: EventKind
    title: str
    reason: str


class ExpectationView(BaseModel):
    """What the tests expected at the move to real money, frozen then. For
    a paper record, what the newest tests expect, not frozen."""

    first_day: date
    created_at: UtcText | None
    strategies: list[dict[str, Any]]
    settings: dict[str, Any]
    yearly_return_low: float | None
    yearly_return_mid: float | None
    yearly_return_high: float | None
    worst_drop: float | None
    turnover_annual: float | None
    #: Trading costs of one year as a share of the book, never an amount.
    drag_annual: float | None
    #: What the tests never recorded.
    missing: list[str] = Field(default_factory=list)


class ProofView(BaseModel):
    sessions: int
    #: Sessions needed at its own Sharpe ratio for 95% confidence that it
    #: is above zero. Null: no number of sessions is enough yet.
    needed: int | None
    sharpe: float | None
    proven: bool
    #: ``Proof`` or ``Not proof yet``.
    words: str


class GapPartView(BaseModel):
    part: Part
    #: Basis points of the value at the start of the month. Negative: it
    #: cost the real result.
    bps: float


class GapMonthView(BaseModel):
    """One calendar month of the gap between the real result and its
    replayed test, split by cause (REQ-LEAD-GAP-10)."""

    #: ``2027-03``.
    month: str
    sessions: int
    gap_bps: float
    parts: list[GapPartView]
    #: How much may stay unexplained before the month says Not explained.
    limit_bps: float
    explained: bool
    verdict: Literal["Explained", "Not explained"]


class LiveRecordView(BaseModel):
    portfolio_id: str
    #: Whose result the first line is: real money, or paper while the
    #: portfolio never traded real money.
    money: Literal["real_money", "paper"] = "real_money"
    #: Null: the portfolio trades nothing yet, so it has no record.
    first_day: date | None
    sessions: int
    points: list[RecordPointView]
    #: The whole gap between the real result and the replayed test.
    gap_sentence: str
    #: The gap split by cause per calendar month, newest first. Percentages
    #: only, never an amount.
    gap_months: list[GapMonthView] = Field(default_factory=list)
    phrase: TrackPhrase
    phrase_words: str
    phrase_reason: str
    proof: ProofView
    expectation: ExpectationView | None
    events: list[RecordEventView]


def build_record_view(
    state: SqliteState, portfolio_id: str, *, min_sessions: int = DEFAULT_MIN_SESSIONS
) -> LiveRecordView:
    first = first_live_day(state, portfolio_id)
    real = first is not None
    if real:
        days = record_series(state, portfolio_id)
        expectations = frozen_expectations(state, portfolio_id)
        expected = expectations[0] if expectations else None
    else:
        first, days = paper_series(state, portfolio_id)
        expected = paper_expectation(state, portfolio_id, first) if first else None
    points = _points(days, expected)
    live = [d.live_return for d in days if d.live_return is not None]
    total = _last(points, "live")
    drop = _worst_drop([p.live for p in points])
    verdict = track_verdict(
        sessions=len(live),
        min_sessions=min_sessions,
        result=None if total is None else total - 1.0,
        expected_low=expected.yearly_return_low if expected else None,
        worst_drop=drop,
        expected_worst_drop=expected.worst_drop if expected else None,
    )
    found = proof(live)
    return LiveRecordView(
        portfolio_id=portfolio_id,
        money="real_money" if real else "paper",
        first_day=first,
        sessions=len(days),
        points=points,
        gap_sentence=_gap_sentence(points, paper=not real and first is not None),
        gap_months=_gap_months(state, portfolio_id) if real else [],
        phrase=verdict.phrase,
        phrase_words=PHRASE_WORDS[verdict.phrase],
        phrase_reason=verdict.reason,
        proof=ProofView(
            sessions=found.sessions,
            needed=found.needed,
            sharpe=found.sharpe,
            proven=found.proven,
            words=found.words,
        ),
        expectation=_expectation_view(expected),
        events=_event_views(
            state, record_events(state, portfolio_id, since=first) if first else []
        ),
    )


def _gap_months(state: SqliteState, portfolio_id: str) -> list[GapMonthView]:
    return [
        GapMonthView(
            month=m.month,
            sessions=m.sessions,
            gap_bps=m.gap_bps,
            parts=[GapPartView(part=p, bps=m.parts_bps[p]) for p in PARTS],
            limit_bps=m.limit_bps,
            explained=m.explained,
            verdict=m.verdict,
        )
        for m in reversed(month_gaps(gap_days(state, portfolio_id)))
    ]


def _event_views(state: SqliteState, events: Sequence[RecordEvent]) -> list[RecordEventView]:
    """The events, each about a strategy led by its name as people read it."""
    from stonks.app.strategy_names import strategy_names

    names = strategy_names(state, (e.strategy_id or "" for e in events))
    return [
        RecordEventView(
            day=e.day,
            kind=e.kind,
            title=e.title,
            reason=f"{names[e.strategy_id]}: {e.reason}" if e.strategy_id else e.reason,
        )
        for e in events
    ]


def _points(days: Sequence[RecordDay], expected: Expectation | None) -> list[RecordPointView]:
    growth = {"live": 1.0, "model": 1.0, "replay": 1.0}
    out: list[RecordPointView] = []
    for i, d in enumerate(days, start=1):
        values: dict[str, float | None] = {}
        for line, r in (("live", d.live_return), ("model", d.model_return),
                        ("replay", d.replay_return)):  # fmt: skip
            if r is None:
                values[line] = None
                continue
            growth[line] *= 1.0 + r
            values[line] = growth[line]
        low = _band(expected.yearly_return_low if expected else None, i)
        high = _band(expected.yearly_return_high if expected else None, i)
        out.append(
            RecordPointView(
                day=d.session_date,
                live=values["live"],
                model=values["model"],
                replay=values["replay"],
                test_low=low,
                test_high=high,
                live_missing=d.live_missing,
                model_missing=d.model_missing,
                replay_missing=d.replay_missing,
            )
        )
    return out


def _band(yearly: float | None, sessions: int) -> float | None:
    if yearly is None:
        return None
    carried = over_sessions(yearly, sessions)
    return None if carried is None else 1.0 + carried


def _last(points: Sequence[RecordPointView], line: str) -> float | None:
    for p in reversed(points):
        value = getattr(p, line)
        if value is not None:
            return float(value)
    return None


def _worst_drop(values: Sequence[float | None]) -> float | None:
    peak = None
    worst = 0.0
    seen = False
    for v in values:
        if v is None:
            continue
        seen = True
        peak = v if peak is None else max(peak, v)
        worst = max(worst, 1.0 - v / peak)
    return worst if seen else None


def _gap_sentence(points: Sequence[RecordPointView], *, paper: bool = False) -> str:
    """The whole gap on the last session both lines have a value for, so
    the two figures always cover the same dates."""
    if not points and paper:
        return "No paper session is recorded yet."
    if not points:
        return "No real-money session is recorded yet."
    both = [
        (i, p) for i, p in enumerate(points, start=1) if p.live is not None and p.replay is not None
    ]
    if not both:
        return (
            f"Over {counted(len(points), 'session')} the gap to the replayed test cannot be worked out yet:"
            " a line has no value."
        )
    sessions, last = both[-1]
    live, replay = float(last.live or 0.0) - 1.0, float(last.replay or 0.0) - 1.0
    gap = live - replay
    side = "ahead of" if gap > 0 else "behind" if gap < 0 else "level with"
    return (
        f"Over {counted(sessions, 'session')} the portfolio returned {live:+.2%} and the replayed"
        f" test {replay:+.2%}: {abs(gap):.2%} {side} it."
    )


def _expectation_view(e: Expectation | None) -> ExpectationView | None:
    if e is None:
        return None
    raw = e.as_dict()
    return ExpectationView(
        first_day=e.first_day,
        created_at=e.created_at or None,
        strategies=raw["strategies"],
        settings=dict(e.settings),
        yearly_return_low=e.yearly_return_low,
        yearly_return_mid=e.yearly_return_mid,
        yearly_return_high=e.yearly_return_high,
        worst_drop=e.worst_drop,
        turnover_annual=e.turnover_annual,
        drag_annual=e.cost_annual,
        missing=list(e.missing),
    )
