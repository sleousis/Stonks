"""What a finished lab run found, kept beside its ledger row (REQ-LAB-UI-7).

The job that ran a lab run is deleted after ``[api] job_retention_days``
and is readable only by its owner. The trial ledger is the shared, lasting
record, so the robustness test results, the benchmark comparison and both
curves over the validation window are stored with it, once, in
``lab_run_results``. Curves are thinned to :data:`MAX_CURVE_POINTS`.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from stonks.app.lab_views import BenchmarkStatsView, EquityPoint
from stonks.app.serialize import FiniteFloat, finite, to_jsonable
from stonks.app.strategies import SurvivalReportView
from stonks.logging import get_logger

_log = get_logger("stonks.app.lab_outcome")

#: Enough for a chart, small enough to keep for every run of a sweep.
MAX_CURVE_POINTS = 250


class LabRunOutcome(BaseModel):
    """The results of one lab run: the best settings over the validation
    window, which the search never tuned on."""

    survival_reports: list[SurvivalReportView] = Field(
        default=[], description="Each robustness test's result and figures."
    )
    benchmark: BenchmarkStatsView | None = Field(
        default=None, description="The best settings against the benchmark; null when off."
    )
    validation_return: FiniteFloat = Field(
        default=None, description="Total return of the best settings over the validation window."
    )
    validation_sharpe: FiniteFloat = None
    validation_max_drawdown: FiniteFloat = None
    equity: list[EquityPoint] = Field(
        default=[], description="Equity of the best settings over the validation window, thinned."
    )
    benchmark_equity: list[EquityPoint] = Field(
        default=[], description="The benchmark on the same dates."
    )
    currency: str | None = Field(
        default=None,
        description="The unit of both curves: the currency the run's tickers are priced in, such "
        "as USD, or GBX for London prices in pence. Null when they differ or one is not known.",
    )

    def without_names(self) -> LabRunOutcome:
        """The same results with no ticker of an equal-weight benchmark, for
        a reader who may not see the universe the run was on."""
        if self.benchmark is None:
            return self
        bench = self.benchmark.model_copy(update={"members": [], "excluded": []})
        return self.model_copy(update={"benchmark": bench})


def curve_points(stamps: Sequence[date], values: Sequence[float]) -> list[EquityPoint]:
    """The curve as at most :data:`MAX_CURVE_POINTS` evenly spaced points,
    always with the first and the last."""
    n = len(stamps)
    if n > MAX_CURVE_POINTS:
        step = (n - 1) / (MAX_CURVE_POINTS - 1)
        picked = [round(i * step) for i in range(MAX_CURVE_POINTS)]
    else:
        picked = list(range(n))
    return [EquityPoint(timestamp=_stamp(stamps[i]), value=float(values[i])) for i in picked]


def price_currency(lake: Any, tickers: Iterable[str]) -> str | None:
    """The one currency ``tickers`` are priced in, as the lake keeps it.
    Research does not convert, so a minor unit stays (``GBX``, see
    ``fx.units``) and a mixed or partly unknown basket has none."""
    wanted = sorted(set(tickers))
    if not wanted:
        return None
    df = lake.sql("SELECT id, currency FROM instruments WHERE id = ANY(?)", [wanted])
    found = {
        str(r["id"]): r["currency"].strip()
        for r in df.to_dict("records")
        if isinstance(r["currency"], str) and r["currency"].strip()
    }
    units = {"GBX" if c == "GBp" else c.upper() for c in found.values()}
    return units.pop() if len(found) == len(wanted) and len(units) == 1 else None


def outcome_of(
    reports: Sequence[Any], validation: Any, currency: str | None = None
) -> LabRunOutcome:
    """The outcome of a run from its survival reports and the backtest
    report of the fitted strategy over the validation window, with the
    ``currency`` its curves are in (:func:`price_currency`)."""
    bench = getattr(validation, "benchmark", None)
    return LabRunOutcome(
        survival_reports=[
            SurvivalReportView(
                test_id=r.test_id,
                passed=r.passed,
                metrics={k: finite(v) for k, v in dict(r.metrics).items()},
                notes=r.notes,
                options=to_jsonable(dict(getattr(r, "options", None) or {})),
                not_needed=bool(getattr(r, "not_needed", False)),
            )
            for r in reports
        ],
        benchmark=BenchmarkStatsView.of(bench) if bench is not None else None,
        validation_return=finite(validation.final_return),
        validation_sharpe=finite(validation.sharpe),
        validation_max_drawdown=finite(validation.max_drawdown),
        equity=curve_points(validation.equity_dates, validation.equity_curve),
        benchmark_equity=(
            curve_points(bench.curve.dates, bench.curve.values) if bench is not None else []
        ),
        currency=currency,
    )


def save_outcome(state: Any, run_id: str, outcome: LabRunOutcome) -> None:
    """Keep ``outcome`` for ``run_id``; the first one stays."""
    state.execute(
        "INSERT OR IGNORE INTO lab_run_results (run_id, result_json, recorded_at) VALUES (?, ?, ?)",
        [run_id, outcome.model_dump_json(), datetime.now(UTC).isoformat(timespec="seconds")],
    )


def load_outcome(state: Any, run_id: str) -> LabRunOutcome | None:
    """The stored outcome, ``None`` for a run without one (it did not
    finish, or it is older than the table)."""
    rows = state.sql("SELECT result_json FROM lab_run_results WHERE run_id = ?", [run_id])
    if not rows:
        return None
    try:
        return LabRunOutcome.model_validate_json(rows[0]["result_json"])
    except ValidationError:
        _log.warning("lab.outcome.unreadable", run_id=run_id)
        return None


def _stamp(value: date) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime(value.year, value.month, value.day)
