"""Lab sweep: run many catalogued strategies through the lab on a ticker
basket and summarise the verdicts (``stonks lab sweep``).

Planning: a strategy with a ``ticker`` parameter trades one symbol, so it
gets one lab run per basket ticker (the ticker pinned for the search, like
``--params '{"ticker": ...}'``); any other strategy is universe-aware and
gets one run over the whole basket. Wrapper strategies (they need an inner
strategy) only run when named explicitly.

Execution: every (strategy, ticker) run is one task of the one process
pool, ``lab.parallel.run_tasks``. The basket's bars are copied once into a
read-only :class:`~stonks.lab.parallel.LakeSnapshot` that every worker
opens; each worker keeps its own state-store connection so every run and
trial still lands in the trial ledger. Each task goes through the same
:func:`~stonks.app.lab.execute_lab_run` as ``stonks lab run`` (its tuner
runs in-process inside the worker: pools never nest). Rows come back in
plan order and do not depend on the worker count; a task that raises
becomes an ``error`` row. Sweeps never register strategies.
"""

from __future__ import annotations

import csv
import json
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, model_validator

from stonks.app.fair_tests import Sender
from stonks.app.lab import LabRunOptions, LabRunRequest, execute_lab_run
from stonks.app.strategies import StrategyRef
from stonks.core.cancel import checkpoint
from stonks.core.csv_cells import escape_formula
from stonks.lab.catalog import is_wrapper, load_strategy_class, resolve_strategy, strategy_catalog
from stonks.lab.dataset import data_tickers
from stonks.lab.governance import hypothesis_problem
from stonks.lab.parallel import LakeSnapshot, ParallelSettings, planned_workers, run_tasks
from stonks.lab.trials import TrialLedger
from stonks.logging import get_logger
from stonks.production.universe import window_tickers
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.strategies.base import strategy_data_tickers
from stonks.universes.base import UNIVERSE_ID_PATTERN

_log = get_logger("stonks.app.sweep")


@dataclass(frozen=True)
class SweepTask:
    """One lab run of a sweep: ``ticker`` is None for a basket-wide run."""

    strategy_id: str
    class_path: str
    ticker: str | None


@dataclass
class SweepRow:
    strategy: str
    ticker: str | None
    verdict: str  # "pass" | "fail" | "error" | "cancelled"
    best_score: float | None = None
    best_params: dict[str, Any] = field(default_factory=dict)
    n_trials: int = 0
    #: Trials of the strategy across every recorded run, this sweep's
    #: included (P2); :func:`with_class_counts` sets it.
    n_trials_class: int = 0
    run_id: str = ""
    #: ``test_id -> {"passed": bool, "metrics": {...}}``.
    survival: dict[str, dict[str, Any]] = field(default_factory=dict)
    error: str | None = None


def plan_sweep(
    tickers: Sequence[str],
    strategies: Sequence[str] | None = None,
    exclude: Sequence[str] = (),
) -> list[SweepTask]:
    """The sweep's tasks in a stable order: strategies by id, tickers in
    basket order. ``strategies`` (ids, class names or ``module:Class``)
    default to every catalogued non-wrapper strategy."""
    if strategies:
        classes = [resolve_strategy(name) for name in strategies]
    else:
        classes = [cls for cls in strategy_catalog().values() if not is_wrapper(cls)]
    skipped = {resolve_strategy(name).id for name in exclude}
    tasks: list[SweepTask] = []
    for cls in sorted({c.id: c for c in classes}.values(), key=lambda c: c.id):
        if cls.id in skipped:
            continue
        class_path = f"{cls.__module__}:{cls.__name__}"
        if any(spec.name == "ticker" for spec in cls.parameter_spec()):
            tasks.extend(SweepTask(cls.id, class_path, t) for t in tickers)
        else:
            tasks.append(SweepTask(cls.id, class_path, None))
    return tasks


@dataclass(frozen=True)
class _Payload:
    settings: Any
    request: LabRunRequest
    snapshot_path: Path
    #: Whose sweep it is: their checks are counted (REQ-FLOW-HONEST-14).
    owner_id: str | None = None


@dataclass
class _WorkerState:
    payload: _Payload
    lake: DuckDBLake
    state: SqliteState


def _open_worker(payload: _Payload) -> _WorkerState:
    """Once per worker: a read-only connection to the basket snapshot and
    a state-store connection for the trial ledger (kept for the worker's
    life)."""
    lake = DuckDBLake(payload.snapshot_path, read_only=True)
    lake.con.execute("SET threads = 1")
    return _WorkerState(payload, lake, SqliteState(payload.settings.state.path))


def _run_task(worker: _WorkerState, task: SweepTask) -> SweepRow:
    payload = worker.payload
    universe = [task.ticker] if task.ticker is not None else list(payload.request.universe)
    request = payload.request.model_copy(
        update={"strategy": StrategyRef(class_path=task.class_path), "universe": universe}
    )
    try:
        cls = load_strategy_class(task.class_path)
        pinned = {"ticker": task.ticker} if task.ticker is not None else None
        result = execute_lab_run(
            payload.settings,
            cls,
            request,
            lake=worker.lake,
            state=worker.state,
            fixed_params=pinned,
            # pools never nest: the tuner runs in this worker
            parallel=ParallelSettings(max_workers=1),
            sender=Sender(owner_id=payload.owner_id),
        ).result
    except Exception as exc:  # one broken strategy must not end the sweep
        _log.warning(
            "sweep.task.failed", strategy=task.strategy_id, ticker=task.ticker, error=str(exc)
        )
        return SweepRow(
            strategy=task.strategy_id,
            ticker=task.ticker,
            verdict="error",
            error=f"{type(exc).__name__}: {exc}",
        )
    return SweepRow(
        strategy=task.strategy_id,
        ticker=task.ticker,
        verdict=result.verdict,
        best_score=_finite(result.best_score),
        best_params=dict(result.best_params),
        n_trials=result.n_trials_run,
        run_id=result.run_id,
        survival={
            r.test_id: {
                "passed": bool(r.passed),
                "not_needed": bool(r.not_needed),
                "metrics": {k: _finite(v) for k, v in dict(r.metrics).items()},
            }
            for r in result.survival_reports
        },
    )


def snapshot_tickers(
    request: LabRunRequest, tasks: Sequence[SweepTask], *, default_benchmark: str = "auto"
) -> list[str]:
    """Every ticker a sweep reads (RS-01), through the lab's shared
    :func:`~stonks.lab.dataset.data_tickers`: the basket, each strategy's
    ``data_tickers()`` (reference tickers it reads but never trades, from
    default params) and the benchmark ticker (``request.benchmark``, else
    ``default_benchmark``)."""
    extra: list[str] = []
    for task in tasks:
        try:
            strategy = resolve_strategy(task.class_path)({})
        except Exception:  # an unbuildable strategy fails in its own task
            continue
        extra.extend(strategy_data_tickers(strategy))
    context = request.model_copy(update={"benchmark": request.benchmark or default_benchmark})
    return data_tickers(context, extra)


def run_sweep(
    settings: Any,
    tasks: Sequence[SweepTask],
    request: LabRunRequest,
    *,
    lake: DuckDBLake,
    parallel: ParallelSettings | None = None,
    done: Sequence[SweepRow] = (),
    on_row: Callable[[SweepRow], None] | None = None,
    checkpoint: Callable[[], None] = checkpoint,
    whole_rows: Callable[[], AbstractContextManager[Any]] = nullcontext,
    owner_id: str | None = None,
) -> list[SweepRow]:
    """Run every task; ``request`` carries the shared lab options and the
    basket (``universe``). Rows come back in task order.

    ``done`` are the rows a run before a restart finished: their tasks do
    not run again. ``on_row`` gets each new row as it finishes.
    ``checkpoint`` (a cancel, or the job memory guard) is called between
    tasks, and ``whole_rows`` is held while they run, so a restart never
    cuts one in the middle. ``owner_id`` is the person the results are
    shown to."""
    if request.registers:
        raise ValueError("a sweep never registers strategies")
    if not tasks:
        return []
    with SqliteState(settings.state.path) as state:
        state.migrate()
    parallel = parallel or settings.lab.parallel
    before = {(row.strategy, row.ticker): row for row in done}
    known = {
        i: before[(t.strategy_id, t.ticker)]
        for i, t in enumerate(tasks)
        if (t.strategy_id, t.ticker) in before
    }
    report = None if on_row is None else (lambda _i, row: on_row(row))
    with LakeSnapshot.build(
        lake,
        snapshot_tickers(request, tasks, default_benchmark=settings.lab.benchmark),
        end=request.end,
    ) as snapshot:
        payload = _Payload(settings, request, snapshot.path, owner_id)
        if planned_workers(len(tasks), settings=parallel) > 1:
            with whole_rows():
                return run_tasks(
                    _run_task,
                    list(tasks),
                    setup=_open_worker,
                    payload=payload,
                    settings=parallel,
                    root_seed=request.seed,
                    label="Sweeping",
                    unit="combination",
                    checkpoint=checkpoint,
                    on_result=report,
                    done=known,
                )
        # In-process: same task function, but close the connections before
        # the snapshot is deleted (Windows cannot delete an open file).
        worker = _open_worker(payload)
        try:
            with whole_rows():
                return run_tasks(
                    _run_task,
                    list(tasks),
                    payload=worker,
                    max_workers=1,
                    root_seed=request.seed,
                    label="Sweeping",
                    unit="combination",
                    checkpoint=checkpoint,
                    on_result=report,
                    done=known,
                )
        finally:
            worker.lake.close()
            worker.state.close()


def class_trial_counts(settings: Any, tasks: Iterable[SweepTask]) -> dict[str, int]:
    """Strategy id -> trials recorded for its class over every lab run."""
    paths = {task.strategy_id: task.class_path for task in tasks}
    with SqliteState(settings.state.path) as state:
        state.migrate()
        ledger = TrialLedger(state, settings.registry.artifacts_dir)
        return {strategy: ledger.n_trials(path) for strategy, path in paths.items()}


def with_class_counts(rows: Iterable[SweepRow], counts: Mapping[str, int]) -> list[SweepRow]:
    """``rows`` with how many settings were ever tried for each strategy, so
    a score never stands without it (P2, REQ-LAB-LEDG-8)."""
    return [replace(row, n_trials_class=counts.get(row.strategy, 0)) for row in rows]


def stopped_rows(tasks: Sequence[SweepTask], rows: Iterable[SweepRow]) -> list[SweepRow]:
    """The rows of a sweep that stopped early, in task order: the finished
    ones as they are, the rest ``cancelled`` (REQ-LAB-SWEEP-7)."""
    done = {(row.strategy, row.ticker): row for row in rows}
    return [
        done.get((t.strategy_id, t.ticker))
        or SweepRow(strategy=t.strategy_id, ticker=t.ticker, verdict="cancelled")
        for t in tasks
    ]


# ---- output ---------------------------------------------------------------------


def row_record(row: SweepRow) -> dict[str, Any]:
    """A flat CSV record: fixed columns, then ``<test>.passed`` and
    ``<test>.<metric>`` for every survival test."""
    record: dict[str, Any] = {
        "strategy": row.strategy,
        "ticker": row.ticker or "*",
        "verdict": row.verdict,
        "best_score": row.best_score,
        "best_params": json.dumps(row.best_params, sort_keys=True, default=str),
        "n_trials": row.n_trials,
        "n_trials_class": row.n_trials_class,
        "run_id": row.run_id,
        "error": row.error or "",
    }
    for test_id, report in row.survival.items():
        record[f"{test_id}.passed"] = "" if report.get("not_needed") else report["passed"]
        for name, value in sorted(report["metrics"].items()):
            record[f"{test_id}.{name}"] = value
    return record


def write_csv(rows: Iterable[SweepRow], path: Path) -> None:
    records = [row_record(r) for r in rows]
    fixed = list(row_record(SweepRow(strategy="", ticker=None, verdict="")))
    extra = sorted({k for rec in records for k in rec} - set(fixed))
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=[*fixed, *extra])
        writer.writeheader()
        writer.writerows({k: escape_formula(v) for k, v in rec.items()} for rec in records)


def write_json(rows: Iterable[SweepRow], path: Path) -> None:
    doc = [asdict(r) for r in rows]
    path.write_text(json.dumps(doc, indent=2, sort_keys=True, default=str), encoding="utf-8")


def _finite(value: Any) -> float | None:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


# ---- API: request and result views -----------------------------------------------------


class SweepRequest(LabRunOptions):
    """A sweep over a basket: ``universe`` (tickers) or ``universe_id`` (every
    member during the window). ``strategies`` default to every catalogued
    non-wrapper strategy. The lab options apply to every run; sweeps never
    register strategies."""

    universe: list[str] = Field(default_factory=list)
    universe_id: str | None = Field(default=None, pattern=UNIVERSE_ID_PATTERN)
    start: date
    end: date
    interval: str = "1d"
    #: Strategy ids, class names or ``module:Class`` (default: all).
    strategies: list[str] | None = Field(default=None, max_length=200)
    exclude: list[str] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def _valid(self) -> Self:
        if self.start >= self.end:
            raise ValueError("start must be before end")
        if not self.universe and not self.universe_id:
            raise ValueError("give universe (tickers) or universe_id")
        if self.registers:
            raise ValueError("a sweep never registers strategies")
        if self.heatmap is not None:
            raise ValueError("a sweep draws no heatmap: run the lab on one strategy")
        # P1 (REQ-LAB-RUN-12): a sweep is a search, so it states what it looks for.
        problem = hypothesis_problem(self.hypothesis, self.premortem)
        if problem:
            raise ValueError(problem)
        plan_sweep(["X"], self.strategies, self.exclude)  # unknown names fail here
        return self


class SweepRowView(BaseModel):
    strategy: str
    #: ``None`` for a basket-wide run.
    ticker: str | None
    #: ``cancelled``: the sweep was stopped before this run ended.
    verdict: Literal["pass", "fail", "error", "cancelled"]
    best_score: float | None = None
    best_params: dict[str, Any] = Field(default_factory=dict)
    #: Settings this run tried.
    n_trials: int = 0
    #: Settings tried for the strategy across every recorded run (P2).
    n_trials_class: int = 0
    run_id: str = ""
    #: ``test_id -> {"passed": bool, "metrics": {...}}``.
    survival: dict[str, dict[str, Any]] = Field(default_factory=dict)
    error: str | None = None


class SweepResultView(BaseModel):
    universe: list[str]
    universe_id: str | None = None
    rows: list[SweepRowView]
    passed: int
    failed: int
    errors: int
    #: Runs that had not ended when the sweep was stopped.
    cancelled: int = 0
    #: The sweep was cancelled, or stopped by the app, before its last run.
    stopped: bool = False
    #: The window every run read.
    start: date | None = None
    end: date | None = None

    @classmethod
    def of(
        cls,
        request: SweepRequest,
        basket: Sequence[str],
        rows: Sequence[SweepRow],
        *,
        stopped: bool = False,
    ) -> SweepResultView:
        def count(verdict: str) -> int:
            return sum(r.verdict == verdict for r in rows)

        return cls(
            universe=list(basket),
            universe_id=request.universe_id,
            rows=[SweepRowView(**asdict(r)) for r in rows],
            passed=count("pass"),
            failed=count("fail"),
            errors=count("error"),
            cancelled=count("cancelled"),
            stopped=stopped,
            start=request.start,
            end=request.end,
        )


def execute_sweep(
    settings: Any,
    request: SweepRequest,
    *,
    lake: DuckDBLake,
    parallel: ParallelSettings | None = None,
    on_plan: Callable[[Callable[[Iterable[SweepRow]], SweepResultView]], None] | None = None,
    **parts: Any,
) -> SweepResultView:
    """Plan and run ``request`` on ``lake`` (the API's sweep job). ``parts``
    are :func:`run_sweep`'s restart hooks (``done``, ``on_row``, ...).

    ``on_plan`` gets, before the first run, a function that turns the rows
    finished so far into the result of a sweep stopped there."""
    basket = list(request.universe) or window_tickers(
        lake, request.universe_id or [], request.start, request.end
    )
    tasks = plan_sweep(basket, request.strategies, request.exclude)
    if not tasks:
        raise ValueError("no strategies left to sweep")
    if on_plan is not None:

        def stopped(rows: Iterable[SweepRow]) -> SweepResultView:
            counted = with_class_counts(
                stopped_rows(tasks, rows), class_trial_counts(settings, tasks)
            )
            return SweepResultView.of(request, basket, counted, stopped=True)

        on_plan(stopped)
    options = request.model_dump(exclude={"strategies", "exclude", "universe", "universe_id"})
    lab_request = LabRunRequest(
        **options,
        strategy=StrategyRef(class_path=tasks[0].class_path),
        universe=basket,
        universe_id=request.universe_id,
    )
    rows = run_sweep(settings, tasks, lab_request, lake=lake, parallel=parallel, **parts)
    rows = with_class_counts(rows, class_trial_counts(settings, tasks))
    return SweepResultView.of(request, basket, rows)
