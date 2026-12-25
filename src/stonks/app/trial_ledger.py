"""TrialLedgerService: read the trial ledger back (BL-04, roadmap 18.7).

Every lab run records its hypothesis, premortem, tuner, budget, dataset and
each trial before and while it tunes (:mod:`stonks.lab.trials`). The
multiple-testing rules (P2) count those trials across every run of a
strategy class, so the ledger is a shared research record like the strategy
registry: anyone who may run the lab may read all of it.
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError
from stonks.app.lab_outcome import LabRunOutcome, load_outcome
from stonks.app.ownership import sees_all
from stonks.app.pagination import CursorPage, Keyset, and_where
from stonks.app.serialize import UtcDatetime, UtcText
from stonks.app.timing_view import TimingView
from stonks.app.trial_settings import TrialsSummary, trials_summary
from stonks.app.universe_access import UniverseAccess
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.timing import TimeSplit
from stonks.lab.trials import LAB_RUN_STOPPED_MESSAGE, TrialLedger
from stonks.lab.verify_checks import VerifyCheck, VerifyCheckStore

#: The run's robustness outcome, apart from how its trials ran (visual audit
#: M5): ``survived`` or ``did_not_survive`` the robustness tests, ``error``
#: when the run crashed, ``running`` while it goes, ``stopped`` when it
#: ended without a verdict. Show this as the run's status.
Robustness = Literal["running", "survived", "did_not_survive", "error", "stopped"]

#: How one trial ran: ``ran`` (a finite score) or ``error`` (no score). It
#: says nothing about robustness.
TrialOutcome = Literal["ran", "error"]

_ROBUSTNESS: dict[str, Robustness] = {
    "pass": "survived",
    "fail": "did_not_survive",
    "error": "error",
}


def robustness_of(verdict: str | None, finished: bool, error: str | None = None) -> Robustness:
    """The run's :data:`Robustness` from its stored verdict. A run someone or
    the app stopped has the verdict ``error`` with the ledger's own words for
    it: nothing broke, so it reads ``stopped`` (REQ-LAB-STATE-2)."""
    if verdict == "error" and error == LAB_RUN_STOPPED_MESSAGE:
        return "stopped"
    if verdict in _ROBUSTNESS:
        return _ROBUSTNESS[verdict]
    return "stopped" if finished else "running"


class LedgerRunView(BaseModel):
    """One recorded lab run: what was tested, why, and how it came out."""

    id: str
    strategy_class: str
    hypothesis: str | None
    premortem: str | None
    tuner: str | None
    objective: str | None
    budget: int | None
    seed: int | None
    started_at: UtcDatetime
    finished_at: UtcDatetime | None
    #: ``None`` while the run is going, or when it stopped without one.
    verdict: Literal["pass", "fail", "error"] | None
    n_trials: int = Field(description="Trials this run evaluated.")
    n_trials_class: int = Field(
        description="Trials of this strategy class across every recorded run (what P2 counts)."
    )
    n_failed: int = Field(description="Trials that failed (no finite score).")
    robustness: Robustness = Field(
        description="The run's status: did the strategy survive the robustness tests. "
        "Independent of the trial counts."
    )
    trials_ran: int = Field(description="Trials that ran to a score.")
    trials_errored: int = Field(description="Trials that ended with no score (same as n_failed).")
    best_score: float | None = Field(description="Best finite objective score, null if none.")
    universe_id: str | None = None
    tickers: int = Field(default=0, description="Tickers in the dataset.")
    interval: str | None = None
    start: str | None = None
    end: str | None = None
    data_read_at: UtcDatetime | None = Field(
        default=None,
        description="When the run read its data (REQ-UX-RESIL-7): a rerun on restated data "
        "is a different result. Null for a run that recorded no manifest.",
    )
    last_verified_at: UtcText | None = Field(
        default=None, description="When verify last checked this run; null if never."
    )
    stale: bool = Field(
        default=False,
        description="The last verify found the score moved or the data under it changed "
        "(REQ-LAB-STATE-3). Show it with last_verified_at.",
    )
    error: str | None = Field(
        default=None, description="Why the run failed, in plain words. Null unless it failed."
    )
    error_detail: str | None = Field(
        default=None,
        description="The raw error of a failed run, for admins only: null for everyone else.",
    )
    started_by: str | None = Field(
        default=None,
        description="Who or what started the run (user:<id>, cli, scheduler, assistant:<session> "
        "or worker:<id>), for admins only: null for everyone else and for older runs.",
    )
    started_by_name: str | None = Field(
        default=None,
        description="The name and email of the person who started the run, for admins only: "
        "null for everyone else and when no person started it.",
    )


class LedgerTrialView(BaseModel):
    trial_index: int
    params: dict[str, Any]
    score: float | None = Field(description="Objective score, null for a failed trial.")
    n_bars: int | None
    n_trades: int | None = Field(
        default=None,
        description="Round trips the trial made in the train window; null when not counted.",
    )
    status: Literal["ok", "failed"]
    outcome: TrialOutcome = Field(
        description="How the trial ran (ran or error); not a robustness verdict."
    )


class LedgerRunDetail(LedgerRunView, TrialsSummary):
    trials: list[LedgerTrialView]
    best_params: dict[str, Any] | None = Field(
        default=None, description="The settings the search picked; null unless the run finished."
    )
    outcome: LabRunOutcome | None = Field(
        default=None,
        description="What the run found: test results, figures and curves over the validation "
        "window. Null when the run did not finish or predates stored results.",
    )
    timing: TimingView | None = Field(
        default=None,
        description="Seconds the run spent reading, scoring, building orders, filling and "
        "reporting, over all its workers, with the slowest part named. Null for a run from "
        "before this was measured, and while it runs.",
    )


#: Newest first, ending in the unique run id (REQ-API-LIST-9).
_RUN_KEYS = Keyset("r.started_at", "r.id")


class TrialLedgerService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def _ledger(self, state: Any) -> TrialLedger:
        return TrialLedger(state, self._ctx.settings.registry.artifacts_dir)

    def _hide_private(
        self, principal: Principal, views: list[LedgerRunView]
    ) -> list[LedgerRunView]:
        """The ledger is shared, but the id of a universe the reader may not
        see is left out (REQ-UNIV-OPEN-5)."""
        named = sorted({v.universe_id for v in views if v.universe_id is not None})
        if not named:
            return views
        seen = set(UniverseAccess(self._ctx).visible_ids(principal, named))
        return [
            v
            if v.universe_id is None or v.universe_id in seen
            else v.model_copy(update={"universe_id": None})
            for v in views
        ]

    def runs(
        self,
        principal: Principal,
        *,
        strategy_class: str | None = None,
        limit: int,
        offset: int,
        cursor: str | None = None,
    ) -> CursorPage[LedgerRunView]:
        """Recorded lab runs, newest first, optionally of one class.
        ``cursor`` continues after a page's ``next_cursor``."""
        require(principal, Permission.LAB_RUN)
        where, params = (
            ("WHERE r.strategy_class = ?", [strategy_class])
            if strategy_class
            else (
                "",
                [],
            )
        )
        after, after_params = _RUN_KEYS.after(cursor)
        with self._ctx.state() as state:
            total = int(state.sql(f"SELECT COUNT(*) FROM lab_runs r {where}", params)[0][0])
            rows = state.sql(
                f"SELECT r.*, {_READ_AT}, COUNT(t.trial_index) AS n_trials,"
                " SUM(CASE WHEN t.status = 'failed' THEN 1 ELSE 0 END) AS n_failed,"
                " MAX(t.score) AS best_score"
                f" FROM lab_runs r LEFT JOIN lab_trials t ON t.run_id = r.id"
                f"{and_where(' ' + where if where else '', after)}"
                f" GROUP BY r.id ORDER BY {_RUN_KEYS.order_by} LIMIT ? OFFSET ?",
                [*params, *after_params, limit + 1, offset],
            )
            ledger = self._ledger(state)
            shown = {str(r["strategy_class"]) for r in rows[:limit]}
            counts = {name: ledger.n_trials(name) for name in shown}
            checks = VerifyCheckStore(state).latest_for_runs(str(r["id"]) for r in rows[:limit])
            admin = sees_all(principal)
            names = _starter_names(state, rows[:limit]) if admin else {}
        next_cursor = _RUN_KEYS.next_cursor(rows, ("started_at", "id"), limit)
        items = self._hide_private(
            principal,
            [
                _run_view(
                    dict(r),
                    admin,
                    counts[str(r["strategy_class"])],
                    check=checks.get(str(r["id"])),
                    names=names,
                )
                for r in rows[:limit]
            ],
        )
        return CursorPage[LedgerRunView](
            items=items, total=total, limit=limit, offset=offset, next_cursor=next_cursor
        )

    def run(self, principal: Principal, run_id: str) -> LedgerRunDetail:
        """One run with every trial and the class's cumulative trial count."""
        require(principal, Permission.LAB_RUN)
        with self._ctx.state() as state:
            rows = state.sql(
                f"SELECT r.*, {_READ_AT}, COUNT(t.trial_index) AS n_trials,"
                " SUM(CASE WHEN t.status = 'failed' THEN 1 ELSE 0 END) AS n_failed,"
                " MAX(t.score) AS best_score"
                " FROM lab_runs r LEFT JOIN lab_trials t ON t.run_id = r.id"
                " WHERE r.id = ? GROUP BY r.id",
                [run_id],
            )
            if not rows:
                raise NotFoundError(f"no lab run {run_id!r} in the trial ledger")
            ledger = self._ledger(state)
            trials = ledger.trials(run_id)
            n_class = ledger.n_trials(rows[0]["strategy_class"])
            outcome = load_outcome(state, run_id)
            check = VerifyCheckStore(state).latest_for_runs([run_id]).get(run_id)
            admin = sees_all(principal)
            names = _starter_names(state, rows) if admin else {}
        full = _run_view(dict(rows[0]), admin, n_class, check=check, names=names)
        [view] = self._hide_private(principal, [full])
        if view.universe_id != full.universe_id and outcome is not None:
            outcome = outcome.without_names()  # they are the hidden universe's members
        summary = trials_summary(view.strategy_class, view.objective, trials)
        return LedgerRunDetail(
            **{**dict(summary), **view.model_dump()},
            trials=[
                LedgerTrialView(
                    trial_index=t.trial_index,
                    params=t.params,
                    score=t.score if math.isfinite(t.score) else None,
                    n_bars=t.n_bars,
                    n_trades=t.n_trades,
                    status=t.status,
                    outcome="ran" if t.status == "ok" else "error",
                )
                for t in trials
            ],
            best_params=json.loads(rows[0]["best_params_json"] or "null"),
            outcome=outcome,
            timing=TimingView.of(
                TimeSplit.from_dict(json.loads(rows[0]["manifest_json"] or "{}").get("timing"))
            ),
        )


def _starter_names(state: Any, rows: list[Any]) -> dict[str, str]:
    """``started_by -> "name (email)"`` for the runs a person started
    (``user:<id>``), for an admin's view (REQ-LAB-ROLE-8)."""
    ids = sorted(
        {
            str(r["started_by"]).removeprefix(_USER)
            for r in rows
            if str(r["started_by"] or "").startswith(_USER)
        }
    )
    if not ids:
        return {}
    marks = ", ".join("?" for _ in ids)
    found = state.sql(f"SELECT id, display_name, email FROM users WHERE id IN ({marks})", ids)
    out: dict[str, str] = {}
    for u in found:
        name = str(u["display_name"] or "").strip()
        email = str(u["email"] or "").strip()
        label = f"{name} ({email})" if name and email else name or email
        if label:
            out[f"{_USER}{u['id']}"] = label
    return out


#: How ``lab_runs.started_by`` names a person (``stonks.lab.trials.starter``).
_USER = "user:"


#: When the run read its data: the manifest's time, read in SQL so the
#: (large) manifest is not parsed per row.
_READ_AT = (
    "CASE WHEN json_valid(r.manifest_json)"
    " THEN json_extract(r.manifest_json, '$.created_at') END AS data_read_at"
)


def _run_view(
    row: dict[str, Any],
    admin: bool,
    n_class: int,
    *,
    check: VerifyCheck | None = None,
    names: dict[str, str] | None = None,
) -> LedgerRunView:
    """One run as the API shows it, with its strategy's ``n_class`` trials
    over every run and its last verify ``check``: the raw error and who
    started it only for an ``admin`` (``names`` maps a person's
    ``started_by`` to their name)."""
    dataset = json.loads(row.get("dataset_json") or "{}")
    best = row.get("best_score")
    universe = dataset.get("universe") or []
    n_trials = int(row.get("n_trials") or 0)
    n_failed = int(row.get("n_failed") or 0)
    return LedgerRunView(
        id=row["id"],
        strategy_class=row["strategy_class"],
        hypothesis=row.get("hypothesis"),
        premortem=row.get("premortem"),
        tuner=row.get("tuner"),
        objective=row.get("objective"),
        budget=row.get("budget"),
        seed=row.get("seed"),
        started_at=row["started_at"],
        finished_at=row.get("finished_at"),
        verdict=row.get("verdict"),
        n_trials=n_trials,
        n_failed=n_failed,
        robustness=robustness_of(
            row.get("verdict"), row.get("finished_at") is not None, row.get("error")
        ),
        n_trials_class=n_class,
        trials_ran=n_trials - n_failed,
        trials_errored=n_failed,
        best_score=float(best) if best is not None and math.isfinite(best) else None,
        universe_id=dataset.get("universe_id"),
        tickers=len(universe) if isinstance(universe, list) else 0,
        interval=dataset.get("interval"),
        start=_edge(dataset.get("full_window"), 0),
        end=_edge(dataset.get("full_window"), -1),
        data_read_at=row.get("data_read_at") or _read_at(row.get("manifest_json")),
        last_verified_at=check.checked_at if check is not None else None,
        stale=bool(check is not None and check.stale),
        error=row.get("error"),
        error_detail=row.get("error_detail") if admin else None,
        started_by=row.get("started_by") if admin else None,
        started_by_name=(names or {}).get(str(row.get("started_by"))) if admin else None,
    )


#: The manifest's top-level ``created_at``. Its keys are sorted, so only
#: ``backtest``, ``config_hash`` and ``costs`` come first, and none of them
#: holds a ``created_at``.
_CREATED_AT = re.compile(r'"created_at": "([0-9T:.+\-]{10,40})"')


def _read_at(manifest_json: Any) -> datetime | None:
    """When the run read its data, for a manifest SQLite cannot parse (one
    with a NaN, which Python's JSON writes): found in the text instead."""
    if not isinstance(manifest_json, str):
        return None
    found = _CREATED_AT.search(manifest_json)
    if not found:
        return None
    try:
        return datetime.fromisoformat(found.group(1))
    except ValueError:
        return None


def _edge(window: Any, i: int) -> str | None:
    return str(window[i]) if isinstance(window, list) and window else None
