"""How to read one strategy's result figures (REQ-STRAT-STATE-4 to 7,
REQ-STRAT-INV-8, REQ-UX-DATA-5).

Every view that carries a strategy's return carries a :class:`StrategyFigures`
next to it: where the result comes from (a backtest, a paper book or a live
one), the days it covers, whether there are too few of them to say anything,
whether the newest one is old and why, and how many lab trials stand behind
the strategy. The console, the API and the assistant read the same answer, so
no surface has to guess.

A strategy whose figures cannot be worked out is marked ``unavailable``
instead of failing the list it sits in.
"""

from __future__ import annotations

import importlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from stonks.auth.principal import Principal
from stonks.config import Settings
from stonks.core.protocols import SurvivalReport
from stonks.ingest.redact import format_exception
from stonks.logging import get_logger
from stonks.production.golive import required_paper_days
from stonks.production.halts import active_halts
from stonks.production.pnl import PnlRow, stale_as_of
from stonks.registry.store import StrategyHandle
from stonks.scheduling.calendar import CalendarRangeError, UnknownCalendarError, get_calendar
from stonks.store.state import SqliteState

__all__ = [
    "FigureReader",
    "ReturnSource",
    "StaleReason",
    "StrategyFigures",
    "StrategyProvenance",
    "load_provenance",
    "may_read_details",
]

_log = get_logger("stonks.app.strategy_figures")

#: Where a return was earned. ``backtest``: on past prices. ``paper``: day by
#: day with no real money. ``live``: with real money.
ReturnSource = Literal["backtest", "paper", "live"]

#: Why the figures are old: the run failed (``run_failed``), it could not
#: update this strategy's test book (``book_failed``), trading is halted
#: (``halted``), prices are missing (``data_missing``) or no run happened
#: (``no_run``).
StaleReason = Literal["run_failed", "book_failed", "halted", "data_missing", "no_run"]

#: The trading run follows the NYSE calendar (``scheduling.config.default_jobs``).
_RUN_CALENDAR = "XNYS"
_TICK_DAY = re.compile(r"^tick_(\d{4}-\d{2}-\d{2})_")
#: Newest runs read to explain old figures.
_RUNS_READ = 50


class StrategyFigures(BaseModel):
    """How to read the result figures of one strategy."""

    source: ReturnSource = Field(
        default="paper",
        description="Where the return was earned: backtest, paper (no real money) or live.",
    )
    first_day: date | None = Field(default=None, description="First day the figures cover.")
    as_of: date | None = Field(default=None, description="Newest day the figures cover.")
    days: int = Field(default=0, description="Days with a value.")
    min_days: int = Field(
        default=0, description="Days the go-live check needs before the figures mean anything."
    )
    too_early: bool = Field(
        default=False,
        description="Fewer days on its test book than min_days, whatever its status: say "
        "'Day N of at least M', never the return or a ratio such as the Sharpe.",
    )
    stale: bool = Field(default=False, description="Older than one trading day.")
    stale_reason: StaleReason | None = Field(
        default=None, description="Why they are old, when known."
    )
    trials: int | None = Field(
        default=None, description="Lab trials run on its class before it was registered."
    )
    unavailable: bool = Field(
        default=False, description="The figures could not be worked out for this strategy."
    )
    unavailable_detail: str | None = Field(
        default=None, description="Why they are unavailable (admins only)."
    )


class StrategyProvenance(BaseModel):
    """Where a strategy came from: the lab run that registered it. Every
    field is null when nothing is on record."""

    lab_run_id: str | None = None
    #: Trials run on its class up to and with that run (P2).
    trials: int | None = None
    hypothesis: str | None = None
    premortem: str | None = None
    #: The first and last day of the prices the lab run tested it on.
    tested_from: date | None = None
    tested_to: date | None = None


def may_read_details(principal: Principal | None) -> bool:
    """Raw reasons are for admins."""
    return principal is not None and principal.role.value == "admin"


def load_provenance(artifact_path: Path) -> StrategyProvenance:
    """The lab provenance in the bundle's ``meta.json``; empty when the file
    is missing or unreadable."""
    try:
        meta = json.loads((artifact_path / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return StrategyProvenance()
    if not isinstance(meta, dict):
        return StrategyProvenance()
    manifest = meta.get("manifest")
    dataset = manifest.get("dataset") if isinstance(manifest, dict) else None
    window = dataset.get("full_window") if isinstance(dataset, dict) else None
    edges = window if isinstance(window, list) and len(window) == 2 else (None, None)
    trials = meta.get("n_trials_total")
    return StrategyProvenance(
        lab_run_id=_text(meta.get("lab_run_id")),
        trials=trials if isinstance(trials, int) and not isinstance(trials, bool) else None,
        hypothesis=_text(meta.get("hypothesis")),
        premortem=_text(meta.get("premortem")),
        tested_from=_day(edges[0]),
        tested_to=_day(edges[1]),
    )


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


@dataclass(frozen=True)
class _Run:
    day: date
    status: str
    summary: dict[str, Any]


def _too_early(status: str, days: int, min_days: int) -> bool:
    """Too few days to quote a result, in every status: an approval by
    override makes four days no more telling (U-06). A strategy that is not
    on trial and has no test book has nothing to be early about."""
    return days < min_days and (days > 0 or status == "shadow")


class FigureReader:
    """Reads how each strategy's figures stand, for one answer: the runs and
    the halts are read once and shared by every row."""

    def __init__(
        self, state: SqliteState, settings: Settings, *, now: datetime | None = None
    ) -> None:
        self._state = state
        self._settings = settings
        self._today = (now or datetime.now(UTC)).date()
        self._runs: list[_Run] | None = None
        self._halt: StaleReason | None = None

    def read(
        self,
        handle: StrategyHandle,
        reports: Sequence[SurvivalReport],
        rows: Sequence[PnlRow],
    ) -> StrategyFigures:
        """The figures of ``rows`` (the whole test book, one row a day)."""
        as_of = rows[-1].day if rows else None
        min_days = required_paper_days(reports, self._settings.golive)
        broken = self._broken(handle)
        stale = (
            as_of is not None
            and broken is None
            and self._book_runs(handle.status)
            and self._is_old(as_of)
        )
        return StrategyFigures(
            first_day=rows[0].day if rows else None,
            as_of=as_of,
            days=len(rows),
            min_days=min_days,
            too_early=_too_early(handle.status, len(rows), min_days),
            stale=stale,
            stale_reason=self._why_old(handle.id, as_of) if stale and as_of else None,
            trials=load_provenance(handle.artifact_path).trials,
            unavailable=broken is not None,
            unavailable_detail=broken,
        )

    def failed(self, handle: StrategyHandle, exc: Exception) -> StrategyFigures:
        """One strategy's figures raised: its row says so, the others show."""
        _log.warning("figures.failed", strategy_id=handle.id, error_type=type(exc).__name__)
        return StrategyFigures(unavailable=True, unavailable_detail=format_exception(exc))

    # ---- internals ---------------------------------------------------------

    @staticmethod
    def _broken(handle: StrategyHandle) -> str | None:
        """Why the strategy can no longer be evaluated, or ``None``. A
        retired one is not evaluated: its stored record still stands."""
        if handle.status == "retired":
            return None
        if not handle.artifact_path.is_dir():
            return f"its saved files are missing: {handle.artifact_path.name}"
        module_name, _, cls_name = handle.class_path.partition(":")
        try:
            getattr(importlib.import_module(module_name), cls_name)
        except Exception as exc:
            return f"its class {handle.class_path} cannot be loaded: {format_exception(exc)}"
        return None

    def _book_runs(self, status: str) -> bool:
        """Whether every trading run should add a day to its test book."""
        production = self._settings.production
        if not production.shadow_enabled:
            return False
        return status == "shadow" or (status == "active" and production.model_books == "all")

    def _is_old(self, as_of: date) -> bool:
        """A whole trading session passed since ``as_of`` without a value.
        Exchange holidays do not count."""
        if not stale_as_of(as_of, self._today):
            return False
        try:
            cal = get_calendar(_RUN_CALENDAR)
            day = as_of + timedelta(days=1)
            while day < self._today:
                if cal.is_trading_day(day):
                    return True
                day += timedelta(days=1)
        except (UnknownCalendarError, CalendarRangeError):
            return True
        return False

    def _why_old(self, strategy_id: str, as_of: date) -> StaleReason | None:
        run = next((r for r in self._read_runs() if r.day > as_of), None)
        if run is None:
            return self._halt or "no_run"
        if run.status == "error":
            return "run_failed"
        outcomes = run.summary.get("shadow")
        mine = next(
            (
                o
                for o in (outcomes if isinstance(outcomes, list) else [])
                if isinstance(o, dict) and o.get("strategy_id") == strategy_id
            ),
            None,
        )
        if run.summary.get("shadow_error") or (mine and mine.get("status") == "failed"):
            return "book_failed"
        return self._halt

    def _read_runs(self) -> list[_Run]:
        """Finished runs, newest first, dry runs left out."""
        if self._runs is None:
            self._halt = self._read_halt()
            self._runs = []
            for row in self._state.sql(
                "SELECT id, started_at, status, summary_json FROM tick_runs"
                " WHERE status != 'running' ORDER BY started_at DESC, rowid DESC LIMIT ?",
                [_RUNS_READ],
            ):
                try:
                    summary = json.loads(row["summary_json"] or "{}")
                except ValueError:
                    summary = {}
                summary = summary if isinstance(summary, dict) else {}
                if summary.get("dry_run"):
                    continue
                found = _TICK_DAY.match(str(row["id"]))
                day = _day(found[1] if found else row["started_at"])
                if day is not None:
                    self._runs.append(_Run(day=day, status=row["status"], summary=summary))
        return self._runs

    def _read_halt(self) -> StaleReason | None:
        """The open global halt as a reason. The operational one opens on
        missing prices or a stuck run."""
        kinds = {h.kind for h in active_halts(self._state, self._today) if h.scope == "global"}
        if not kinds:
            return None
        return "data_missing" if kinds == {"operational"} else "halted"
