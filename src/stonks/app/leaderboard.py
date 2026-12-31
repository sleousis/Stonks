"""LeaderboardService: strategies side by side, and one tear sheet each
(roadmap 13.6).

The leaderboard ranks every registered strategy by its verdict: approved and
still passing the go-live check first, then ready to approve, then the ones
still on trial, then the ones that failed a test (REQ-STRAT-INV-8). Equal
verdicts go by evidence level, then by name (REQ-LEAD-LIB-3). It can also
rank by worst drawdown or trades, never by a return or a Sharpe ratio. The
model book the tick keeps for each (``shadow_portfolio_snapshots``) gives the
value curve, and from it the return, Sharpe, Sortino and worst drawdown.
Next to it: how to read those figures (``figures``: paper or live, the period,
too early, old, the trials behind it), the model book's trades, the orders it
placed in real books and how many survival tests passed. A strategy whose
figures cannot be worked out is marked and never blanks the others
(REQ-STRAT-STATE-7).

A strategy almost the same as one listed above it (the same rules, or daily
test returns that moved together) carries ``almost_same_as`` so a list folds
it under that entry (REQ-LEAD-LIB-8, :mod:`stonks.app.strategy_twins`). The
board also says how many strategies that finished their paper period did as
well as their test suggested, every status counted (REQ-LEAD-LIB-9,
:mod:`stonks.app.track_record`).

A tear sheet is one strategy on one page: the same figures, the value curve,
monthly returns, recent model-book trades, the survival verdicts from its
lab run, the go-live report and the status history. It reads stored data
only; a fresh backtest stays in the lab.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Literal

from pydantic import BaseModel

from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError
from stonks.app.golive import GoLiveReport, GoLiveService
from stonks.app.operations import PnlRowView, ShadowDecisionView
from stonks.app.price_currency import model_book_currencies, price_views
from stonks.app.serialize import UtcDatetime, UtcText, finite
from stonks.app.strategies import StatusChangeView, StrategyDetail, StrategyService
from stonks.app.strategy_evidence import EvidenceReader, built_strategy
from stonks.app.strategy_figures import FigureReader, StrategyFigures, may_read_details
from stonks.app.strategy_names import StrategyNamed, approved_by_override
from stonks.app.strategy_trials import strategy_trials
from stonks.app.strategy_twins import (
    StrategyTwin,
    TwinCandidate,
    find_twins,
    read_meta,
    stored_test_returns,
)
from stonks.app.track_record import PaperEntry, TrackRecord, track_record
from stonks.auth.principal import Principal
from stonks.backtest import metrics
from stonks.config import GoLivePolicy, Settings
from stonks.core.protocols import SurvivalReport, needed
from stonks.insights.models import MonthlyReturn
from stonks.logging import get_logger
from stonks.production.evidence_level import LEVELS, EvidenceKey
from stonks.production.golive import (
    PaperPeriod,
    StrategyRecord,
    gate_passes,
    load_paper_period,
)
from stonks.production.pnl import PnlRow, load_pnl
from stonks.production.trial_rerun import latest_rerun
from stonks.registry.reviews import review_states
from stonks.registry.store import StatusChange, StrategyHandle, StrategyRegistry
from stonks.store.state import SqliteState

_log = get_logger("stonks.app.leaderboard")

PERIODS_PER_YEAR = 252
#: No sort by return or Sharpe ratio, on any route (REQ-LEAD-LIB-3).
SortKey = Literal["verdict", "drawdown", "trades"]
#: What older clients still ask for. The answer is the order by verdict.
_WITHDRAWN_SORTS = ("sharpe", "return")


def current_sort(value: object) -> object:
    """``value`` with a withdrawn sort turned into the order by verdict."""
    return "verdict" if value in _WITHDRAWN_SORTS else value


class PaperFigures(BaseModel):
    """The model book's result. Every figure is null without two days."""

    days: int
    first_day: date | None
    latest_day: date | None
    latest_value: float | None
    #: The currency of ``latest_value``: the one the model book's instruments
    #: share, null when they differ or it is unknown.
    currency: str | None = None
    total_return: float | None
    cagr: float | None
    sharpe: float | None
    sortino: float | None
    max_drawdown: float | None
    volatility: float | None
    #: Filled model-book trades.
    trades: int


class LeaderboardRow(StrategyNamed):
    rank: int
    strategy_id: str
    class_path: str
    status: str
    paper: PaperFigures
    #: How to read ``paper``: source, period, too early, old, trials.
    figures: StrategyFigures
    #: Settings the lab ever tried for it (P2), 0 when the lab never ran it.
    n_trials: int = 0
    #: Filled orders this strategy placed in real (paper or live) books.
    book_trades: int
    #: When it last went live; null unless it is live now.
    live_since: UtcDatetime | None
    survival_passed: int
    survival_total: int
    #: The go-live gate's verdict; null for a stopped strategy or when the
    #: check could not run.
    golive_passed: bool | None
    #: Approved without a passing approval check, by an override (U-14).
    approved_by_override: bool = False
    #: An approved strategy past its periodic review date (REQ-STRAT-MON-4).
    review_due: bool = False
    #: Its evidence level in the library (REQ-LEAD-LIB-2).
    level: EvidenceKey = "idea"
    #: The entry listed above that this one is almost the same as, so a list
    #: folds it there (REQ-LEAD-LIB-8); null for an entry of its own.
    almost_same_as: StrategyTwin | None = None


class LeaderboardView(BaseModel):
    rows: list[LeaderboardRow]
    sort: SortKey
    #: Days of history behind the figures (the longest model book).
    as_of: date | None
    #: Finished paper periods that did as well as their test (REQ-LEAD-LIB-9).
    track_record: TrackRecord | None = None


class RerunPointView(BaseModel):
    day: date
    #: Growth of 1 since it went on trial.
    growth: float


class RerunMoveView(BaseModel):
    """A past value that revised data moved."""

    day: date
    old: float
    new: float
    found_at: UtcText


class TrialRerunView(BaseModel):
    """The exact version on trial, rerun over its days on trial with today's
    data (REQ-LEAD-GAP-9). It counts no look."""

    since: date
    #: The last session it covers, null when the rerun failed.
    through: date | None
    ran_at: UtcText
    #: Why the last rerun failed, null when it did not.
    missing: str | None
    points: list[RerunPointView]
    moves: list[RerunMoveView]


class TearSheetView(BaseModel):
    strategy: StrategyDetail
    paper: PaperFigures
    #: How to read ``paper``: source, period, too early, old, trials.
    figures: StrategyFigures
    curve: list[PnlRowView]
    #: The currency ``curve`` is in: the one the model book's instruments
    #: share, null when they differ or it is unknown.
    currency: str | None = None
    monthly_returns: list[MonthlyReturn]
    recent_trades: list[ShadowDecisionView]
    book_trades: int
    live_since: UtcDatetime | None
    golive: GoLiveReport | None
    status_history: list[StatusChangeView]
    #: The weekly rerun of the version on trial, null before the first one.
    rerun: TrialRerunView | None = None


def _rerun_view(state: SqliteState, strategy_id: str) -> TrialRerunView | None:
    found = latest_rerun(state, strategy_id)
    if found is None:
        return None
    return TrialRerunView(
        since=found.on_trial_since,
        through=found.through,
        ran_at=found.ran_at,
        missing=found.missing,
        points=[RerunPointView(day=d, growth=v) for d, v in found.points],
        moves=[
            RerunMoveView(day=m.day, old=m.old_growth, new=m.new_growth, found_at=m.found_at)
            for m in found.moves
        ],
    )


def paper_figures(rows: Sequence[PnlRow], trades: int) -> PaperFigures:
    """Figures of a daily value curve (``load_pnl`` rows)."""
    if len(rows) < 2:
        last = rows[-1] if rows else None
        return PaperFigures(
            days=len(rows),
            first_day=rows[0].day if rows else None,
            latest_day=last.day if last else None,
            latest_value=finite(last.total_value) if last else None,
            total_return=None,
            cagr=None,
            sharpe=None,
            sortino=None,
            max_drawdown=None,
            volatility=None,
            trades=trades,
        )
    curve = [r.total_value for r in rows]
    returns = [r.daily_return for r in rows[1:] if r.daily_return is not None]
    years = metrics.years_spanned([r.day for r in rows])
    total = curve[-1] / curve[0] - 1.0 if curve[0] > 0 else None
    vol = float(_std(returns)) * math.sqrt(PERIODS_PER_YEAR) if len(returns) >= 2 else None
    return PaperFigures(
        days=len(rows),
        first_day=rows[0].day,
        latest_day=rows[-1].day,
        latest_value=finite(curve[-1]),
        total_return=finite(total),
        cagr=finite(metrics.cagr(curve[0], curve[-1], years)) if years > 0 else None,
        sharpe=finite(metrics.sharpe(returns, PERIODS_PER_YEAR)) if len(returns) >= 2 else None,
        sortino=finite(metrics.sortino(returns, PERIODS_PER_YEAR)) if returns else None,
        max_drawdown=finite(min(r.drawdown for r in rows)),
        volatility=finite(vol),
        trades=trades,
    )


def monthly_returns(rows: Sequence[PnlRow]) -> list[MonthlyReturn]:
    """Month-end over previous month-end value (the first month from its
    first day), oldest first."""
    ends: dict[str, float] = {}
    starts: dict[str, float] = {}
    for r in rows:
        key = r.day.strftime("%Y-%m")
        starts.setdefault(key, r.total_value)
        ends[key] = r.total_value
    out: list[MonthlyReturn] = []
    prev: float | None = None
    for key in sorted(ends):
        base = prev if prev is not None else starts[key]
        out.append(
            MonthlyReturn(month=key, value=finite(ends[key] / base - 1.0) if base > 0 else None)
        )
        prev = ends[key]
    return out


def _std(values: Sequence[float]) -> float:
    n = len(values)
    mean = sum(values) / n
    return math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1))


def _judged(row: LeaderboardRow) -> bool:
    """Enough days for its ratios to mean something (REQ-STRAT-STATE-4)."""
    return not row.figures.unavailable and row.figures.days >= max(row.figures.min_days, 2)


def _verdict_order(row: LeaderboardRow) -> int:
    """Best verdict first: see the module doc."""
    if row.status == "retired":
        return 6
    if row.figures.unavailable:
        return 5
    if row.status == "active":
        return 0 if row.golive_passed else 2
    if row.golive_passed:
        return 1
    return 4 if row.survival_passed < row.survival_total else 3


def _sort_key(row: LeaderboardRow, key: SortKey) -> tuple[float, float, int, str, str]:
    """Ascending: the lowest key is rank 1. A strategy with too few days
    ranks after every judged one, whatever its few days say. Ties go by
    evidence level and then by name, never by a return or a ratio."""
    p = row.paper
    tie = (
        -LEVELS.index(row.level),
        (row.strategy_name or row.strategy_id).casefold(),
        row.strategy_id,
    )
    verdict = float(_verdict_order(row))
    if key == "trades":
        return (-float(p.trades + row.book_trades), verdict, *tie)
    if key == "drawdown":  # closer to 0 is better
        drop = -p.max_drawdown if _judged(row) and p.max_drawdown is not None else math.inf
        return (drop, verdict, *tie)
    return (verdict, 0.0, *tie)


class StrategyReads:
    """What one answer reads of each strategy, read once: its test book, its
    reports and its paper period. A read that fails is not kept, so every
    reader meets the failure itself."""

    def __init__(self, state: SqliteState, registry: StrategyRegistry, settings: Settings) -> None:
        self._state = state
        self._registry = registry
        self._universe = settings.production.universe
        self._books: dict[str, list[PnlRow]] = {}
        self._reports: dict[str, list[SurvivalReport]] = {}
        self._periods: dict[str, PaperPeriod] = {}

    def book(self, strategy_id: str) -> list[PnlRow]:
        if strategy_id not in self._books:
            self._books[strategy_id] = load_pnl(self._state, strategy_id=strategy_id)
        return self._books[strategy_id]

    def reports(self, strategy_id: str) -> list[SurvivalReport]:
        if strategy_id not in self._reports:
            self._reports[strategy_id] = self._registry.get_reports(strategy_id)
        return self._reports[strategy_id]

    def period(self, handle: StrategyHandle) -> PaperPeriod:
        """The period the go-live gate and the evidence level judge."""
        if handle.id not in self._periods:
            self._periods[handle.id] = load_paper_period(
                self._state,
                self._registry,
                handle.id,
                production_universe=self._universe,
                record=StrategyRecord(handle, self.reports(handle.id), self.book(handle.id)),
            )
        return self._periods[handle.id]


class LeaderboardService:
    def __init__(self, context: AppContext, strategies: StrategyService) -> None:
        self._ctx = context
        self._strategies = strategies
        self._golive = GoLiveService(context)

    def leaderboard(
        self,
        *,
        sort: SortKey = "verdict",
        include_retired: bool = False,
        principal: Principal | None = None,
    ) -> LeaderboardView:
        """``principal`` is the signed-in caller: only an admin reads why a
        strategy's figures are unavailable."""
        rows: list[LeaderboardRow] = []
        latest: date | None = None
        with self._ctx.state() as state:
            registry = self._ctx.registry_on(state)
            every = registry.list_all()
            handles = [h for h in every if include_retired or h.status != "retired"]
            reads = StrategyReads(state, registry, self._ctx.settings)
            record = install_track_record(reads, every, self._ctx.settings.golive)
            reader = FigureReader(state, self._ctx.settings)
            evidence = EvidenceReader(state, registry, self._ctx.settings)
            model_trades = _counts(
                state,
                "SELECT strategy_id, COUNT(*) AS n FROM shadow_decisions"
                " WHERE status = 'filled' GROUP BY strategy_id",
            )
            book_trades = _counts(
                state,
                "SELECT strategy_id, COUNT(*) AS n FROM orders WHERE status = 'filled'"
                " AND strategy_id IS NOT NULL GROUP BY strategy_id",
            )
            due = {
                r.strategy_id
                for r in review_states(
                    state,
                    datetime.now(UTC).date(),
                    self._ctx.settings.registry.review_days(),
                    strategy_ids=[h.id for h in handles if h.status == "active"],
                )
                if r.due
            }
            overridden = approved_by_override(state, [h.id for h in handles])
            for h in handles:
                trades = (model_trades.get(h.id, 0), book_trades.get(h.id, 0))
                row = _row(state, registry, reads, reader, h, trades, due=h.id in due)
                row.approved_by_override = h.id in overridden
                day = row.paper.latest_day
                if day and (latest is None or day > latest):
                    latest = day
                row.level = _level(evidence, h, reads)
                if h.status != "retired":
                    row.golive_passed = self._golive_passed(h, reads)
                rows.append(row)
        for row in rows:
            if not may_read_details(principal):
                row.figures.unavailable_detail = None
        rows.sort(key=lambda r: _sort_key(r, sort))
        for i, row in enumerate(rows, start=1):
            row.rank = i
        with self._ctx.state() as state:
            currencies = model_book_currencies(self._ctx, state, [r.strategy_id for r in rows])
        for row in rows:
            row.paper.currency = currencies.get(row.strategy_id)
        by_id = {h.id: h for h in handles}
        try:
            twins = find_twins([twin_candidate(by_id[r.strategy_id]) for r in rows])
        except Exception as exc:  # folding never blanks the board
            _log.warning("leaderboard.twins_failed", error=type(exc).__name__)
            twins = {}
        for row in rows:
            row.almost_same_as = twins.get(row.strategy_id)
        return LeaderboardView(rows=rows, sort=sort, as_of=latest, track_record=record)

    def tear_sheet(self, strategy_id: str, principal: Principal | None = None) -> TearSheetView:
        detail = self._strategies.get(strategy_id)  # NotFoundError for an unknown id
        with self._ctx.state() as state:
            registry = self._ctx.registry_on(state)
            history = registry.status_history(strategy_id)
            handle = next(h for h in registry.list_all() if h.id == strategy_id)
            reports = registry.get_reports(strategy_id)
            pnl = load_pnl(state, strategy_id=strategy_id)
            figures = FigureReader(state, self._ctx.settings).read(handle, reports, pnl)
            if figures.unavailable:
                pnl = []
            if not may_read_details(principal):
                figures.unavailable_detail = None
            trades = int(
                state.sql(
                    "SELECT COUNT(*) FROM shadow_decisions WHERE strategy_id = ?"
                    " AND status = 'filled'",
                    [strategy_id],
                )[0][0]
            )
            book = int(
                state.sql(
                    "SELECT COUNT(*) FROM orders WHERE strategy_id = ? AND status = 'filled'",
                    [strategy_id],
                )[0][0]
            )
            recent = state.sql(
                "SELECT * FROM shadow_decisions WHERE strategy_id = ?"
                " ORDER BY as_of DESC, id DESC LIMIT 25",
                [strategy_id],
            )
            currency = model_book_currencies(self._ctx, state, [strategy_id]).get(strategy_id)
            rerun = _rerun_view(state, strategy_id)
        golive = None
        if detail.status != "retired":
            try:
                golive = self._golive.check(strategy_id)
            except NotFoundError:
                raise
            except Exception as exc:  # a gate that cannot run leaves the sheet readable
                _log.warning(
                    "tearsheet.golive_failed", strategy_id=strategy_id, error=type(exc).__name__
                )
        trades_shown = [_decision_view(dict(r)) for r in recent]
        price_views(self._ctx, trades_shown)
        return TearSheetView(
            strategy=detail,
            paper=paper_figures(pnl, trades).model_copy(update={"currency": currency}),
            figures=figures,
            curve=[_row_view(r) for r in pnl],
            monthly_returns=monthly_returns(pnl),
            currency=currency,
            recent_trades=trades_shown,
            book_trades=book,
            live_since=_live_since(detail.status, history),
            golive=golive,
            status_history=detail.status_history,
            rerun=rerun,
        )

    def _golive_passed(self, handle: StrategyHandle, reads: StrategyReads) -> bool | None:
        """The verdict of the strategy's go-live report, without the report."""
        try:
            return gate_passes(reads.period(handle), self._ctx.settings.golive)
        except Exception as exc:  # one broken strategy never blanks the board
            _log.warning(
                "leaderboard.golive_failed", strategy_id=handle.id, error=type(exc).__name__
            )
            return None


def _row(
    state: SqliteState,
    registry: StrategyRegistry,
    reads: StrategyReads,
    reader: FigureReader,
    handle: StrategyHandle,
    trades: tuple[int, int],
    *,
    due: bool,
) -> LeaderboardRow:
    """One strategy's row. Nothing about it can fail the board: what cannot
    be read leaves the row with no figures and the reason for admins."""
    paper = paper_figures([], 0)
    passed = total = tried = 0
    live_since = None
    try:
        tried = strategy_trials(state, handle.id, handle.class_path)
        reports = reads.reports(handle.id)
        judged = needed(reports)
        passed, total = sum(1 for r in judged if r.passed), len(judged)
        live_since = _live_since(handle.status, registry.status_history(handle.id))
        pnl = reads.book(handle.id)
        figures = reader.read(handle, reports, pnl)
        if not figures.unavailable:
            paper = paper_figures(pnl, trades[0])
    except Exception as exc:
        figures = reader.failed(handle, exc)
    return LeaderboardRow(
        rank=0,
        strategy_id=handle.id,
        class_path=handle.class_path,
        status=handle.status,
        paper=paper,
        figures=figures,
        n_trials=tried,
        book_trades=trades[1],
        live_since=live_since,
        survival_passed=passed,
        survival_total=total,
        golive_passed=None,
        review_due=due,
    )


def _level(reader: EvidenceReader, handle: StrategyHandle, reads: StrategyReads) -> EvidenceKey:
    try:
        paper = (reads.period(handle), reads.book(handle.id))
        strategy = built_strategy(handle.class_path, handle.params)
        return reader.read(handle, strategy, paper=paper).level
    except Exception as exc:  # one broken strategy never blanks the board
        _log.warning("leaderboard.level_failed", strategy_id=handle.id, error=type(exc).__name__)
        return "idea"


def twin_candidate(handle: StrategyHandle) -> TwinCandidate:
    return TwinCandidate(
        strategy_id=handle.id,
        class_path=handle.class_path,
        params=handle.params,
        returns=stored_test_returns(read_meta(handle.artifact_path)),
    )


def install_track_record(
    reads: StrategyReads,
    handles: Sequence[StrategyHandle],
    policy: GoLivePolicy,
) -> TrackRecord | None:
    """Every strategy of every status. One whose test reports cannot be
    read has no expectation, so it never counts as doing well. One whose
    model book cannot be read is left out and logged. When nothing can be
    worked out the board has no figure."""
    entries: list[PaperEntry] = []
    for h in handles:
        try:
            pnl = reads.book(h.id)
        except Exception as exc:
            _log.warning("leaderboard.track_record_skipped", strategy_id=h.id, error=str(exc))
            continue
        try:
            reports = reads.reports(h.id)
        except Exception as exc:
            _log.warning("leaderboard.track_record_reports", strategy_id=h.id, error=str(exc))
            reports = []
        entries.append(
            PaperEntry(
                status=h.status, points=[(r.day, r.total_value) for r in pnl], reports=reports
            )
        )
    try:
        return track_record(entries, policy)
    except Exception as exc:  # the figure never blanks the board
        _log.warning("leaderboard.track_record_failed", error=type(exc).__name__)
        return None


def _counts(state: SqliteState, query: str) -> dict[str, int]:
    return {r["strategy_id"]: int(r["n"]) for r in state.sql(query)}


def _live_since(
    status: str, history: Sequence[StatusChange] | Sequence[StatusChangeView]
) -> datetime | None:
    if status != "active":
        return None
    for change in reversed(list(history)):
        if change.to_status == "active":
            return datetime.fromisoformat(change.created_at)
    return None


def _row_view(r: PnlRow) -> PnlRowView:
    return PnlRowView(
        day=r.day,
        total_value=r.total_value,
        daily_change=finite(r.daily_change),
        daily_return=finite(r.daily_return),
        days_elapsed=r.days_elapsed,
        cumulative_return=finite(r.cumulative_return),
        drawdown=r.drawdown,
    )


def _decision_view(r: dict[str, object]) -> ShadowDecisionView:
    return ShadowDecisionView.model_validate(r)
