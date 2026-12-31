"""Lab orchestration: preflight → pre-register → tune → fit → survival suite → verdict.

Every run gets a ``run_id`` and a reproducibility manifest (BL-06). The
suite runs on a fresh copy of the dataset embargoed for the fitted
strategy (:func:`suite_dataset`). With a
:class:`~stonks.lab.trials.TrialLedger` the run is pre-registered (hypothesis,
premortem, tuner, budget, dataset, manifest) **before** tuning, every trial
is recorded after it, and the verdict at the end (``error`` when it
crashes). Trials reach the ledger as they finish, through a run-scoped
trial sink (:func:`~stonks.lab.tuning.base.trial_sink`), so a cancel or a
crash cannot hide trials that already ran (P2). A search where every trial
failed ends the run with :class:`~stonks.lab.tuning.base.TuningFailed`
(verdict ``error``), never a best score of 0.0. The run's ``parallel``
worker count caps every pool in the run
(:func:`~stonks.lab.parallel.run_max_workers`), and the ledger row gets a
heartbeat while the run is alive, so the reaper only closes runs whose
process is gone. Before any of that the BL-37 preflight
(:func:`~stonks.lab.preflight.run_preflight`) checks data coverage, audit
flags and universe membership: its errors stop the run, its warnings are
logged and stored in the manifest. A dataset with a ``universe_id`` and no
tickers first gets that universe's members over the window, and with a
``data_ensurer`` their missing bars are fetched before the preflight
(:func:`~stonks.lab.universe_data.prepare_dataset`). Survival tests with a ``bind_run(ctx)`` hook receive a
:class:`~stonks.lab.trials.LabRunContext` before the suite runs.

With ``heatmap`` options the runner sweeps two parameters around the
tuned set right after tuning (:mod:`stonks.lab.heatmap`, 22.5). Every
cell joins the run's trials before the suite sees the count (P2), the
winner stays the tuner's (the ledger stores its trial index and params),
and the plateau report is laid over the map.

Progress (docs/design/live-progress.md, 4.1): the run plans its stages
(:func:`lab_run_stages`) on the current progress step and reports each one,
so a job shows "Tuning: trial 7 of 20" instead of one number for hours.
With a ``job_id`` the ledger row links the job to its trials.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from stonks.config import Settings, configured_secrets
from stonks.core.cancel import Cancelled, checkpoint
from stonks.core.params import tunable_only
from stonks.core.progress import current, plan, step
from stonks.core.protocols import (
    Objective,
    Strategy,
    SurvivalReport,
    Tuner,
    survived,
)
from stonks.core.resources import WORKERS_LOST_MESSAGE, WorkersLost
from stonks.core.timing import RunClock, TimeSplit, measure
from stonks.ingest.redact import format_exception
from stonks.lab.dataset import LabDataset
from stonks.lab.ensure_shortfall import EnsureShortfall
from stonks.lab.governance import ranks_universe
from stonks.lab.heatmap import HeatmapOptions, ParameterHeatmap, pick_axes, plateau_overlay
from stonks.lab.manifest import build_manifest, build_recipe, collect_seeds
from stonks.lab.offload.settings import LabOffloadSettings
from stonks.lab.parallel import ParallelSettings, run_max_workers
from stonks.lab.preflight import (
    PreflightError,
    PreflightIssue,
    PreflightReport,
    ensure_issue,
    forecast_issues,
    run_preflight,
)
from stonks.lab.run_heartbeat import keep_alive
from stonks.lab.survival.base import SurvivalSuite, TuningSetup
from stonks.lab.survival.capacity import CapacityTest
from stonks.lab.survival.forecast_skill import ForecastSkillTest
from stonks.lab.survival.model_vs_equal_weight import (
    ModelVsEqualWeightTest,
    has_equal_weight_baseline,
)
from stonks.lab.survival.plateau import PlateauOptions
from stonks.lab.survival.rank_gap import RankGapTest, gap_twin
from stonks.lab.trial_memory import RunParking, TrialMemory, same_search
from stonks.lab.trials import (
    LAB_RUN_STOPPED_MESSAGE,
    LabRunContext,
    LabRunSpec,
    LineageEvidence,
    TrialLedger,
    TrialMatrix,
    TrialRecord,
    new_run_id,
    trials_from_tuning,
)
from stonks.lab.tuning.base import (
    TuningFailed,
    evaluate_candidates,
    fix_params,
    trial_memory,
    trial_sink,
    tune_and_fit,
)
from stonks.lab.universe_data import prepare_or_warn
from stonks.logging import get_logger
from stonks.strategies.base import strategy_data_tickers

_log = get_logger("stonks.lab.runner")

#: What everyone reads in the trial ledger when a run crashed. The exception
#: itself is kept in ``lab_runs.error_detail`` for admins.
LAB_RUN_CRASH_MESSAGE = (
    "The run stopped because of a problem on our side. Try again. "
    "If it happens again, ask an admin to look at the details."
)
#: What everyone reads when every trial of the search failed. The first
#: trial error is kept in ``lab_runs.error_detail`` for admins.
LAB_RUN_TUNING_FAILED_MESSAGE = (
    "Every trial of the search failed, so the run has no result. "
    "Ask an admin to look at the details."
)

#: Runs of a class on one validation window before the reuse warning, when
#: the runner has no settings (``[lab] window_reuse_limit``).
DEFAULT_WINDOW_REUSE_LIMIT = 10
#: Free parameters a run may tune before it warns of overfitting, when the
#: runner has no settings (``[lab] free_params_limit``, REQ-LAB-TUNE-9).
DEFAULT_FREE_PARAMS_LIMIT = 5

__all__ = [
    "DEFAULT_FREE_PARAMS_LIMIT",
    "DEFAULT_WINDOW_REUSE_LIMIT",
    "LAB_RUN_CRASH_MESSAGE",
    "LAB_RUN_STOPPED_MESSAGE",
    "LAB_RUN_TUNING_FAILED_MESSAGE",
    "LabRunResult",
    "LabRunner",
    "costs_are_zero",
    "lab_run_stages",
    "suite_dataset",
    "with_strategy_references",
]


def lab_run_stages(
    *,
    ensure: bool = False,
    heatmap: bool = False,
    benchmark: bool = False,
    register: bool = False,
) -> list[tuple[str, str, float]]:
    """A lab run's progress stages ``(key, label, weight)`` in the order
    they run. Weights are rough shares of the run's time: tuning and the
    survival suite are nearly all of it. ``benchmark`` and ``register`` are
    the service's stages after the runner's (``app.lab``)."""
    stages: list[tuple[str, str, float]] = []
    if ensure:
        stages.append(("ensure", "Fetching missing data", 4))
    stages += [("data", "Loading data", 2), ("preflight", "Checking data", 1)]
    stages += [("tuning", "Tuning", 45), ("fit", "Fitting the best settings", 2)]
    if heatmap:
        stages.append(("heatmap", "Parameter heatmap", 10))
    stages += [("survival", "Robustness tests", 44), ("verdict", "Deciding the verdict", 1)]
    if benchmark:
        stages.append(("benchmark", "Comparing with the benchmark", 1))
    if register:
        stages.append(("register", "Putting it on trial", 1))
    return stages


def costs_are_zero(costs: Any) -> bool:
    """True when a ``CostModelSettings`` (or ``None``) charges nothing
    (``CostModelSettings.charges_nothing``, BL-13)."""
    if costs is None:
        return True
    charges_nothing = getattr(costs, "charges_nothing", None)
    return bool(charges_nothing()) if callable(charges_nothing) else False


def with_strategy_references(
    dataset: Any, strategy_cls: type[Strategy], params: Mapping[str, Any] | None = None
) -> Any:
    """``dataset`` with the tickers ``strategy_cls(params)`` reads but does
    not trade added to its ``reference_tickers`` (RS-01), so the preflight
    checks them and every snapshot and modified lake copies them. Unchanged
    when the dataset has no such field or the strategy can't be built here
    (tuning then reports the error)."""
    with_references = getattr(dataset, "with_references", None)
    if not callable(with_references):
        return dataset
    try:
        strategy = strategy_cls(dict(params or {}))
    except Exception as exc:  # the tuner builds it again and reports the error
        _log.info("lab.references.unavailable", error=str(exc))
        return dataset
    return with_references(strategy_data_tickers(strategy))


def one_setting(strategy_cls: type[Strategy], fixed_params: Mapping[str, Any] | None) -> bool:
    """Whether ``strategy_cls`` has no tunable value left once
    ``fixed_params`` are pinned."""
    return not tunable_only(fix_params(strategy_cls.parameter_spec(), dict(fixed_params or {})))


def suite_dataset(dataset: Any, strategy: Strategy) -> Any:
    """What the survival suite runs on: a fresh copy of ``dataset`` (so a
    per-run attribute such as ``stitched_oos_report`` never leaks into the
    next run) with the embargo ``strategy``'s label horizon needs
    (``LabDataset.for_strategy``, BL-20)."""
    if dataclasses.is_dataclass(dataset) and not isinstance(dataset, type):
        dataset = dataclasses.replace(dataset)
    for_strategy = getattr(dataset, "for_strategy", None)
    return for_strategy(strategy) if callable(for_strategy) else dataset


def _asked_to_stop() -> bool:
    """True when the job around this run was cancelled or stopped: the cancel
    interrupts a lake query, which then raises an error of its own."""
    try:
        checkpoint()
    except Cancelled:
        return True
    return False


@dataclass
class LabRunResult:
    strategy_cls: type[Strategy]
    best_params: dict[str, Any]
    best_score: float
    strategy: Strategy
    survival_reports: list[SurvivalReport]
    verdict: str  # "pass" | "fail"
    run_id: str = ""
    #: The tuner's ``(params, score)`` trials, in evaluation order.
    history: list[tuple[dict[str, Any], float]] = field(default_factory=list)
    trials: list[TrialRecord] = field(default_factory=list)
    #: Per-bar trial returns (T x N) when the tuner reported them.
    trial_matrix: TrialMatrix | None = None
    n_trials_run: int = 0
    #: Cumulative trials of this strategy class across ledgered runs
    #: (equals ``n_trials_run`` without a ledger).
    n_trials_class: int = 0
    #: Trials across the run's research family (roadmap 22.9), 0 outside one.
    n_trials_family: int = 0
    hypothesis: str | None = None
    premortem: str | None = None
    manifest: dict[str, Any] = field(default_factory=dict)
    #: The BL-37 preflight report (``None`` when turned off or it crashed).
    preflight: PreflightReport | None = None
    #: The parameter heatmap around the tuned set (22.5), when asked for.
    heatmap: ParameterHeatmap | None = None
    #: Index (in ``trials``) of the tuner's winner, ``None`` when no trial
    #: matches it (a tuner that reports a winner it did not try).
    best_trial_index: int | None = None
    #: What the tuner did with a search larger than the budget, in plain
    #: words (a sampled grid, REQ-LAB-TUNE-10), else ``None``.
    search_note: str | None = None

    @property
    def timing(self) -> TimeSplit | None:
        """Where the run's time went, by part (REQ-LEAD-SPEED-6)."""
        return TimeSplit.from_dict(self.manifest.get("timing"))

    @property
    def artifact_meta(self) -> dict[str, Any]:
        """Lab provenance for the registered artifact's ``meta.json``
        (``ArtifactBundle(meta=...)`` or ``registry.artifact.update_meta``)."""
        meta: dict[str, Any] = {
            "lab_run_id": self.run_id,
            "n_trials_total": self.n_trials_class,
            "hypothesis": self.hypothesis,
            "premortem": self.premortem,
            "manifest": self.manifest,
        }
        meta.update(self.ic_meta)
        if self.heatmap is not None:
            meta["heatmap"] = self.heatmap.to_dict()
        return meta

    @property
    def ic_meta(self) -> dict[str, Any]:
        """``ic_estimate`` (and its horizon) from the ``signal_ic`` report,
        for BL-08's alpha normalisation; empty when the run had none."""
        return ic_meta_of(self.survival_reports)


def ic_meta_of(reports: Sequence[SurvivalReport]) -> dict[str, Any]:
    """``ic_estimate`` and ``ic_horizon`` from a ``signal_ic`` report, else empty."""
    for report in reports:
        if report.test_id != "signal_ic":
            continue
        estimate = report.metrics.get("ic_estimate")
        if estimate is None or not math.isfinite(estimate):
            return {}
        return {
            "ic_estimate": float(estimate),
            "ic_horizon": int(report.metrics.get("ic_horizon") or 0),
        }
    return {}


class LabRunner:
    def __init__(
        self,
        tuner: Tuner,
        objective: Objective,
        suite: SurvivalSuite,
        budget: int = 20,
        ledger: TrialLedger | None = None,
        settings: Any = None,
        *,
        preflight: bool = True,
        strict_preflight: bool = False,
        data_ensurer: Any = None,
        shortfall: EnsureShortfall | None = None,
        heatmap: HeatmapOptions | None = None,
        parallel: ParallelSettings | None = None,
        job_id: str | None = None,
        parking: RunParking | None = None,
        started_by: str | None = None,
        lineage: LineageEvidence | None = None,
    ) -> None:
        """``ledger`` persists runs and trials (``None``: in-memory only);
        ``settings`` feeds the manifest's config hash and default costs.
        ``preflight`` runs the BL-37 data checks first (errors stop the
        run, warnings are logged); ``strict_preflight`` makes every
        warning an error. ``data_ensurer`` (a
        :class:`~stonks.ingest.ensure.DataEnsurer`, opt in) fetches the
        universe's missing bars before the preflight. ``shortfall`` is what a
        fetch that ran before this run (the chained ``lab_ensure`` job) could
        not get: the preflight names it. ``heatmap`` sweeps two
        parameters after tuning on ``parallel`` workers (module doc).
        ``job_id`` is the job running the run, stored on its ledger row.
        ``parking`` (needs a ``ledger``) keeps the finished trials when a
        restart parks the run and goes on from them after the start
        (:mod:`stonks.lab.trial_memory`). ``started_by`` records who or
        what started the run on its ledger row
        (:func:`~stonks.lab.trials.starter`, REQ-LAB-LEDG-10). ``lineage``
        is what the person already saw of this strategy: the luck bar
        counts it (REQ-FLOW-HONEST-4)."""
        self._lineage = lineage
        self._tuner = tuner
        self._objective = objective
        self._suite = suite
        self._budget = budget
        self._ledger = ledger
        self._settings = settings
        self._preflight = preflight
        self._strict_preflight = strict_preflight
        self._data_ensurer = data_ensurer
        self._shortfall = shortfall
        self._heatmap = heatmap
        self._parallel = parallel
        self._job_id = job_id
        self._parking = parking if ledger is not None else None
        self._started_by = started_by

    def run(
        self,
        strategy_cls: type[Strategy],
        dataset: LabDataset,
        fixed_params: Mapping[str, Any] | None = None,
        *,
        hypothesis: str | None = None,
        premortem: str | None = None,
        family: str | None = None,
    ) -> LabRunResult:
        """``fixed_params`` pin params for tuning (e.g. a
        ``MacroRegimeFilter``'s inner strategy, a ticker); survival tests
        that re-tune keep them pinned, plus the strategy's non-tunable params.
        ``hypothesis`` / ``premortem`` are recorded before tuning starts.
        ``family`` names the research session the run belongs to (roadmap
        22.9): tests that count trials see the whole family's count."""
        class_path = f"{strategy_cls.__module__}:{strategy_cls.__name__}"
        budget = self._budget_for(strategy_cls, fixed_params)
        if self._heatmap is not None:  # a bad axis name fails before any work
            pick_axes(strategy_cls.parameter_spec(), self._heatmap, set(fixed_params or {}))
        # the pretraining cutoff rule (roadmap 23.11) and the check that the
        # model is installed (REQ-ADV-FCAST-8) hold even with the preflight
        # off, and before any data is fetched
        blocking = forecast_issues(dataset, strategy_cls, fixed_params)
        if blocking:
            _log.error(
                "lab.forecast_refused", strategy=class_path, codes=[i.code for i in blocking]
            )
            raise PreflightError(PreflightReport(blocking))
        plan(lab_run_stages(heatmap=self._heatmap is not None))
        with step("data", "Loading data", weight=2):
            dataset, ensured, missed = prepare_or_warn(
                dataset, ensurer=self._data_ensurer, strategy=strategy_cls
            )
            dataset = with_strategy_references(dataset, strategy_cls, fixed_params)
        with step("preflight", "Checking data", weight=1):
            preflight, preflight_record = self._run_preflight(
                strategy_cls, dataset, class_path, fixed_params, missed or self._shortfall
            )
        seeds = collect_seeds(self._tuner, self._suite.tests)
        manifest = self._manifest(dataset, seeds, strategy_cls, fixed_params)
        if ensured is not None:
            manifest["ensure"] = ensured.model_dump(mode="json")
        if preflight_record is not None:
            manifest["preflight"] = preflight_record
        memory = TrialMemory(self._parking.asked) if self._parking is not None else None
        resumed = self._resumable(manifest, memory)
        run_id = resumed or new_run_id()
        # a run that goes on after a restart passed this check when it began
        reuse = None if resumed else self._window_reuse(class_path, manifest)
        free = self._free_params(strategy_cls, fixed_params)
        extra = [i for i in (reuse, free) if i is not None]
        if extra:
            # the warnings ride with the preflight's, also when it was off
            preflight = preflight or PreflightReport([])
            preflight.issues.extend(extra)
            manifest["preflight"] = preflight.to_dict()
            if not preflight.ok:
                raise PreflightError(preflight)
        if self._ledger is not None:
            self._reap_stale_runs()
        recorded = 0
        if self._ledger is not None and resumed is not None:
            recorded = self._ledger.reopen_run(run_id, manifest)
        elif self._ledger is not None:
            tuner_seed = seeds.get("tuner")
            self._ledger.start_run(
                LabRunSpec(
                    strategy_class=class_path,
                    hypothesis=hypothesis,
                    premortem=premortem,
                    tuner=type(self._tuner).__name__,
                    objective=str(getattr(self._objective, "name", type(self._objective).__name__)),
                    budget=budget,
                    seed=tuner_seed if isinstance(tuner_seed, int) else None,
                    dataset=manifest.get("dataset") or {},
                    manifest=manifest,
                    family=family,
                    job_id=self._job_id,
                    started_by=self._started_by,
                ),
                run_id=run_id,
            )
        _log.info("lab.run.start", run_id=run_id, strategy=class_path, hypothesis=hypothesis)
        if costs_are_zero(getattr(dataset, "costs", None)):
            # BL-13: a cost-free backtest overstates every edge.
            _log.warning(
                "lab.zero_costs",
                run_id=run_id,
                strategy=class_path,
                hint="every backtest of this run ignores fees, spread and impact; "
                "configure [backtest.costs] or pass a cost model",
            )
        cap = self._parallel.resolved_workers() if self._parallel is not None else None
        clock = RunClock()
        try:
            with run_max_workers(cap), self._alive(run_id), measure() as clock:
                result = self._run(
                    strategy_cls,
                    dataset,
                    fixed_params,
                    run_id,
                    class_path,
                    manifest,
                    family,
                    memory=memory,
                    recorded=recorded,
                )
        except BaseException as exc:
            self._record_timing(run_id, manifest, clock.split())
            if self._ledger is not None:
                try:
                    if self._park(run_id, memory):
                        self._ledger.park_run(run_id)
                    else:
                        error, detail = self._failure(exc)
                        self._ledger.finish_run(run_id, "error", error=error, error_detail=detail)
                except Exception as exc:  # keep the run's own exception
                    _log.warning("lab.ledger.finish_failed", run_id=run_id, error=str(exc))
            raise
        result.hypothesis, result.premortem = hypothesis, premortem
        result.preflight = preflight
        self._record_timing(run_id, manifest, clock.split())
        if self._ledger is not None:
            self._ledger.finish_run(
                run_id,
                "pass" if result.verdict == "pass" else "fail",
                best_trial_index=result.best_trial_index,
                best_params=result.best_params,
            )
            if resumed is not None:
                TrialMemory.forget(self._ledger.trials_dir, run_id)
        return result

    def _window_reuse(self, class_path: str, manifest: Mapping[str, Any]) -> PreflightIssue | None:
        """``reused_window`` when the class was already scored on this
        run's validation window ``[lab] window_reuse_limit`` times or more,
        so the window has become in-sample (REQ-LAB-DATA-13, P7). A warning,
        an error with the strict preflight. ``None`` without a ledger."""
        limit = (
            self._settings.lab.window_reuse_limit
            if isinstance(self._settings, Settings)
            else DEFAULT_WINDOW_REUSE_LIMIT
        )
        if self._ledger is None or limit <= 0:
            return None
        window = list((manifest.get("dataset") or {}).get("val_window") or [])
        try:
            n = self._ledger.n_runs_on_window(class_path, window)
        except Exception as exc:  # a count must never block a run
            _log.warning("lab.window_reuse.failed", strategy=class_path, error=str(exc))
            return None
        if n < limit:
            return None
        _log.warning("lab.window_reuse", strategy=class_path, runs=n, val_window=window)
        return PreflightIssue(
            "reused_window",
            "error" if self._strict_preflight else "warning",
            f"this strategy was already scored {n} times on the validation window "
            f"{window[0]} to {window[1]}, so the window no longer tests it fairly: "
            "judge it on a later window before trusting the result",
            {"runs": n, "limit": limit, "val_window": window},
        )

    def _free_params(
        self, strategy_cls: type[Strategy], fixed_params: Mapping[str, Any] | None
    ) -> PreflightIssue | None:
        """``many_free_params`` when the run tunes more parameters than
        ``[lab] free_params_limit`` (REQ-LAB-TUNE-9, P4): each extra one
        gives the search more room to fit noise. Pinned params do not count.
        Always a warning, also with the strict preflight: it is about the
        strategy, not the data, and the suite still judges the result."""
        limit = (
            self._settings.lab.free_params_limit
            if isinstance(self._settings, Settings)
            else DEFAULT_FREE_PARAMS_LIMIT
        )
        if limit <= 0:
            return None
        try:
            space = fix_params(strategy_cls.parameter_spec(), dict(fixed_params or {}))
        except ValueError:  # a bad pin fails the run in its own words
            return None
        n = len(tunable_only(space))
        if n <= limit:
            return None
        _log.warning("lab.free_params", strategy=strategy_cls.__name__, free=n, limit=limit)
        return PreflightIssue(
            "many_free_params",
            "warning",
            f"this run tunes {n} settings, more than the limit of {limit}: each extra setting "
            "makes it easier to overfit the past, so pin the ones you can and trust the "
            "result less",
            {"free_params": n, "limit": limit},
        )

    def _budget_for(
        self, strategy_cls: type[Strategy], fixed_params: Mapping[str, Any] | None
    ) -> int:
        """One trial when nothing is left to tune: the same setting tried
        again is no second trial, and copies of it have no spread for the
        luck bar to measure (REQ-FLOW-HONEST-4)."""
        return 1 if one_setting(strategy_cls, fixed_params) else self._budget

    def _resumable(self, manifest: dict[str, Any], memory: TrialMemory | None) -> str | None:
        """The parked ledger run this one goes on with, its trials loaded
        into ``memory``; ``None`` for a new run. When the data or the search
        changed meanwhile its scores no longer hold, so a new run starts
        (the old trials still count, P2). So does one whose run got a verdict
        meanwhile, which is frozen (REQ-LAB-LEDG-9)."""
        old = self._parking.resume_run_id if self._parking is not None else None
        if old is None or memory is None or self._ledger is None:
            return None
        run = self._ledger.run(old)
        if run is None or run.get("verdict") is not None:
            return None
        if not same_search(run["manifest"], manifest):
            _log.warning("lab.resume.changed", run_id=old)
            self._ledger.finish_run(old, "error", error=LAB_RUN_STOPPED_MESSAGE)
            TrialMemory.forget(self._ledger.trials_dir, old)
            return None
        n = memory.load(self._ledger.trials_dir, old)
        manifest["resumed"] = {
            "trials": n,
            # the code that scored those trials, when a restart changed it
            "git_sha": run["manifest"].get("git_sha"),
            "source_hash": run["manifest"].get("source_hash"),
        }
        if "timing" in run["manifest"]:
            manifest["timing"] = run["manifest"]["timing"]
        _log.info("lab.resume", run_id=old, trials=n)
        return old

    def _record_timing(self, run_id: str, manifest: dict[str, Any], split: TimeSplit) -> None:
        """Keep where the run's time went (REQ-LEAD-SPEED-6): its own
        seconds, on top of those before a restart. Never fails the run."""
        before = TimeSplit.from_dict(manifest.get("timing"))
        timing = split if before is None else before + split
        manifest["timing"] = timing.to_dict()
        _log.info("lab.run.timing", run_id=run_id, slowest=timing.slowest, **timing.to_dict())
        if self._ledger is None:
            return
        try:
            self._ledger.record_timing(run_id, timing)
        except Exception as exc:
            _log.warning("lab.ledger.timing_failed", run_id=run_id, error=str(exc))

    def _park(self, run_id: str, memory: TrialMemory | None) -> bool:
        """Save the finished trials when the run ends for a restart."""
        if self._parking is None or memory is None or self._ledger is None:
            return False
        if not self._parking.asked():
            return False
        memory.save(self._ledger.trials_dir, run_id)
        self._parking.parked(run_id)
        _log.info("lab.parked", run_id=run_id, trials=len(memory))
        return True

    def _failure(self, exc: BaseException) -> tuple[str, str | None]:
        """The plain message and the raw error the ledger keeps for a failed
        run. A crash keeps its exception with secrets scrubbed (shown to
        admins only); a run stopped from outside (a cancel) keeps none."""
        if not isinstance(exc, Exception) or _asked_to_stop():
            return LAB_RUN_STOPPED_MESSAGE, None
        secrets = configured_secrets(self._settings) if isinstance(self._settings, Settings) else []
        if isinstance(exc, TuningFailed):
            message = LAB_RUN_TUNING_FAILED_MESSAGE
        elif isinstance(exc, WorkersLost):
            message = WORKERS_LOST_MESSAGE
        else:
            message = LAB_RUN_CRASH_MESSAGE
        return message, format_exception(exc, secrets)

    def _lease_seconds(self) -> float:
        if isinstance(self._settings, Settings):
            return float(self._settings.lab.offload.lease_seconds)
        return LabOffloadSettings().lease_seconds

    def _reap_stale_runs(self) -> None:
        """Close ledger runs left without a verdict past the lease (their
        process died), so their budget counts before this run is judged."""
        assert self._ledger is not None
        try:
            reaped = self._ledger.reap_unfinished(self._lease_seconds())
        except Exception as exc:  # the reaper must never block a run
            _log.warning("lab.reap.failed", error=str(exc))
            return
        if reaped:
            _log.info("lab.reap.done", runs=reaped)

    @contextmanager
    def _alive(self, run_id: str) -> Iterator[None]:
        """Keep the run's ledger row alive while the block runs
        (:mod:`stonks.lab.run_heartbeat`)."""
        path = getattr(getattr(self._ledger, "state", None), "_path", None)
        if self._ledger is None or not isinstance(path, Path):
            yield
            return
        with keep_alive(path, run_id, self._lease_seconds()):
            yield

    def _run(
        self,
        strategy_cls: type[Strategy],
        dataset: LabDataset,
        fixed_params: Mapping[str, Any] | None,
        run_id: str,
        class_path: str,
        manifest: dict[str, Any],
        family: str | None = None,
        *,
        memory: TrialMemory | None = None,
        recorded: int = 0,
    ) -> LabRunResult:
        setup = TuningSetup(
            tuner=self._tuner,
            objective=self._objective,
            budget=self._budget_for(strategy_cls, fixed_params),
            fixed_params=dict(fixed_params or {}),
        )
        sink = _TrialCollector(self._ledger, run_id, recorded=recorded)
        if memory is not None:
            memory.on_reuse = sink.remember
        whole_trials = self._parking.whole_trials if self._parking is not None else nullcontext
        try:
            with whole_trials(), trial_sink(sink), trial_memory(memory):
                strategy, tuned = tune_and_fit(
                    strategy_cls, dataset, setup, setup.fixed_params, require_score=True
                )
        except TuningFailed as exc:
            sink.store(*sink.records(exc.tuned))
            raise
        with whole_trials(), trial_sink(sink), trial_memory(memory):
            tuned = self._try_without_gap(strategy, dataset, tuned)
        trials, matrix = sink.records(tuned)
        sink.store(trials, matrix)
        best_index = _winner_index(trials, tuned.best_params, tuned.best_score)
        # read before the suite: a test that re-tunes runs the tuner again
        search_note = _search_note(self._tuner)
        if search_note is not None:
            manifest["search_note"] = search_note
        heatmap: ParameterHeatmap | None = None
        stages = current()
        if self._heatmap is not None:
            if memory is not None:
                memory.on_reuse = None  # a heatmap cell has no seed in the ledger
            with whole_trials(), trial_memory(memory):
                tuned, heatmap = self._sweep(strategy_cls, dataset, setup, tuned, run_id)
            if heatmap is None:
                stages.child_status("heatmap", "skipped")
            if heatmap is not None:  # the cells join the trials after the sweep
                trials, matrix = sink.records(tuned)
                sink.store(trials, matrix)
        if self._ledger is not None:
            n_class = self._ledger.n_trials(class_path)
            n_family = self._ledger.n_trials_family(family) if family else 0
            n_searched = self._ledger.n_trials_searched(class_path, family)
        else:
            n_class = len(trials)
            n_family = len(trials) if family else 0
            n_searched = len(trials)
        _log.info(
            "lab.tune.done",
            run_id=run_id,
            best_params=tuned.best_params,
            best_score=tuned.best_score,
            trials=len(trials),
            trials_class=n_class,
        )

        # Tests that re-tune (walk-forward, re-tuning MCPT) use the same
        # tuner / objective / budget that picked ``strategy``; tests that
        # judge the search itself (deflated Sharpe, PBO) get the trials.
        ctx = LabRunContext(
            setup=setup,
            run_id=run_id,
            ledger=self._ledger,
            trials=trials,
            trial_matrix=matrix,
            n_trials_run=len(trials),
            n_trials_class=n_class,
            n_trials_family=n_family,
            n_trials_searched=n_searched,
            family=family,
            one_setting=one_setting(strategy_cls, fixed_params),
            lineage=self._lineage,
        )
        suite = self._suite_for(strategy)
        for test in suite.tests:
            bind = getattr(test, "bind_tuning", None)
            if callable(bind):
                bind(setup)
            bind_run = getattr(test, "bind_run", None)
            if callable(bind_run):
                bind_run(ctx)
        # the seeds the tests use now that they know the run (BL-06)
        manifest["seeds"] = collect_seeds(self._tuner, suite.tests)
        if self._ledger is not None:
            self._ledger.update_seeds(run_id, manifest["seeds"])

        reports = suite.run(strategy, suite_dataset(dataset, strategy))
        with step("verdict", "Deciding the verdict", weight=1):
            if heatmap is not None:
                heatmap = self._overlay(heatmap, strategy_cls, setup, reports)
            # RS-39: an empty suite tested nothing, so it can't pass
            verdict = "pass" if survived(reports) else "fail"

        _log.info(
            "lab.survival.done",
            run_id=run_id,
            verdict=verdict,
            reports=[{"test": r.test_id, "passed": r.passed} for r in reports],
        )

        return LabRunResult(
            strategy_cls=strategy_cls,
            best_params=dict(tuned.best_params),
            best_score=tuned.best_score,
            strategy=strategy,
            survival_reports=list(reports),
            verdict=verdict,
            run_id=run_id,
            history=[(dict(p), float(s)) for p, s in tuned.history],
            trials=trials,
            trial_matrix=matrix,
            n_trials_run=len(trials),
            n_trials_class=n_class,
            n_trials_family=n_family,
            manifest=manifest,
            heatmap=heatmap,
            best_trial_index=best_index,
            search_note=search_note,
        )

    def _try_without_gap(self, strategy: Strategy, dataset: LabDataset, tuned: Any) -> Any:
        """``tuned`` with one more trial when the winner has a separate sell
        rank: the same settings without it. Its result shows both, so both
        count (P2, REQ-LEAD-RANK-12). The winner is unchanged."""
        twin = gap_twin(strategy)
        if twin is None:
            return tuned
        params = dict(twin.params)
        if any(all(params.get(k) == v for k, v in p.items()) for p, _ in tuned.history):
            return tuned  # the search tried it already
        seed = collect_seeds(self._tuner, []).get("tuner")
        found = evaluate_candidates(
            type(twin),
            [params],
            self._objective,
            dataset,
            parallel=self._parallel or ParallelSettings(),
            root_seed=seed if isinstance(seed, int) else 0,
            log_prefix="rank_gap",
        )
        history = [*tuned.history, *((dict(t.params), t.score) for t in found)]
        trials = None if tuned.trials is None else [*tuned.trials, *found]
        return dataclasses.replace(tuned, history=history, trials=trials)

    def _sweep(
        self,
        strategy_cls: type[Strategy],
        dataset: LabDataset,
        setup: TuningSetup,
        tuned: Any,
        run_id: str,
    ) -> tuple[Any, ParameterHeatmap | None]:
        """The heatmap around the tuned set and ``tuned`` with the sweep's
        trials appended (they count, P2; the winner is unchanged)."""
        from stonks.lab.heatmap import sweep_heatmap

        assert self._heatmap is not None
        space = fix_params(strategy_cls.parameter_spec(), setup.fixed_params)
        if pick_axes(space, self._heatmap) is None:
            _log.info("lab.heatmap.skipped", run_id=run_id, reason="fewer than two tunables")
            return tuned, None
        seed = collect_seeds(self._tuner, []).get("tuner")
        heatmap, cells = sweep_heatmap(
            strategy_cls,
            space,
            tuned.best_params,
            dataset,
            self._objective,
            self._heatmap,
            parallel=self._parallel,
            seed=seed if isinstance(seed, int) else 0,
        )
        _log.info(
            "lab.heatmap.done",
            run_id=run_id,
            x=heatmap.x,
            y=heatmap.y,
            cells=len(cells),
            fast=heatmap.fast,
        )
        history = [*tuned.history, *((c.params, c.score) for c in cells)]
        trials = None if tuned.trials is None else [*tuned.trials, *cells]
        return dataclasses.replace(tuned, history=history, trials=trials), heatmap

    def _overlay(
        self,
        heatmap: ParameterHeatmap,
        strategy_cls: type[Strategy],
        setup: TuningSetup,
        reports: list[SurvivalReport] | Any,
    ) -> ParameterHeatmap:
        """``heatmap`` with the plateau report laid over it, when the suite ran one."""
        report = next((r for r in reports if r.test_id == "plateau"), None)
        test = next((t for t in self._suite.tests if getattr(t, "id", None) == "plateau"), None)
        step = getattr(getattr(test, "options", None), "step", None)
        space = fix_params(strategy_cls.parameter_spec(), setup.fixed_params)
        return plateau_overlay(
            heatmap, report, space, step=float(step) if step is not None else PlateauOptions().step
        )

    def _suite_for(self, strategy: Any) -> SurvivalSuite:
        """The run's suite, plus ``forecast_skill`` for a strategy that
        forecasts through the forecaster seam (roadmap 23.11) and
        ``model_vs_equal_weight`` for a trained ranking model
        (REQ-LEAD-RANK-19): each model must beat its baselines whatever
        preset was asked for. A strategy with a separate sell rank also gets
        ``rank_gap`` (REQ-LEAD-RANK-12) and one that ranks its whole universe
        ``capacity`` (REQ-LEAD-RANK-15), both for information."""
        ids = {getattr(t, "id", None) for t in self._suite.tests}
        extra: list[Any] = []
        if ForecastSkillTest.id not in ids and callable(getattr(strategy, "forecaster", None)):
            extra.append(ForecastSkillTest())
        if ModelVsEqualWeightTest.id not in ids and has_equal_weight_baseline(strategy):
            extra.append(ModelVsEqualWeightTest())
        if RankGapTest.id not in ids and gap_twin(strategy) is not None:
            extra.append(RankGapTest())
        if CapacityTest.id not in ids and ranks_universe(strategy):
            extra.append(CapacityTest())
        if not extra:
            return self._suite
        return SurvivalSuite([*self._suite.tests, *extra])

    def _run_preflight(
        self,
        strategy_cls: type[Strategy],
        dataset: LabDataset,
        class_path: str,
        fixed_params: Mapping[str, Any] | None = None,
        shortfall: EnsureShortfall | None = None,
    ) -> tuple[PreflightReport | None, dict[str, Any] | None]:
        """The preflight report and its manifest record. Raises
        :class:`PreflightError` on errors. A preflight that crashes never
        blocks the run: it is logged and recorded as an error string. With
        the preflight off, a data fetch that fell short is still reported."""
        if not self._preflight and shortfall is None:
            return None, None
        try:
            if self._preflight:
                report = run_preflight(
                    dataset,
                    strategy_cls,
                    strict=self._strict_preflight,
                    params=fixed_params,
                    shortfall=shortfall,
                )
            else:
                assert shortfall is not None
                universe = list(dict.fromkeys(dataset.universe))
                report = PreflightReport(
                    [ensure_issue(dataset, universe, shortfall, strict=self._strict_preflight)]
                )
        except Exception as exc:
            _log.warning("lab.preflight.failed", strategy=class_path, error=str(exc))
            return None, {"error": str(exc)}
        for issue in report.warnings:
            _log.warning(
                "lab.preflight.warning", strategy=class_path, code=issue.code, hint=issue.message
            )
        if not report.ok:
            _log.error(
                "lab.preflight.error",
                strategy=class_path,
                codes=[i.code for i in report.errors],
            )
            raise PreflightError(report)
        return report, report.to_dict()

    def _manifest(
        self,
        dataset: LabDataset,
        seeds: dict[str, Any],
        strategy_cls: type[Strategy] | None = None,
        fixed_params: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            recipe = build_recipe(
                self._tuner,
                self._objective,
                self._suite.tests,
                budget=(
                    self._budget
                    if strategy_cls is None
                    else self._budget_for(strategy_cls, fixed_params)
                ),
                heatmap=self._heatmap,
                fixed_params=fixed_params,
            )
            return build_manifest(
                self._settings,
                dataset,
                seeds,
                strategy=strategy_cls,
                params=fixed_params,
                recipe=recipe,
            )
        except Exception as exc:  # provenance must never block a lab run
            _log.warning("lab.manifest.failed", error=str(exc))
            return {"seeds": seeds, "error": str(exc)}


class _TrialCollector:
    """The run's trial sink: writes each finished trial to the ledger at
    once (P2) and keeps its seed, so the final trial list carries seeds."""

    def __init__(self, ledger: TrialLedger | None, run_id: str, *, recorded: int = 0) -> None:
        """``recorded``: trials the ledger already holds for the run (it goes
        on after a restart), so new rows come after them."""
        self._ledger = ledger
        self._run_id = run_id
        self._seeds: dict[int, int | None] = {}
        self._written = recorded

    def remember(self, outcomes: Sequence[Any], seeds: Sequence[int | None]) -> None:
        """Note the seeds of trials the ledger already has."""
        for outcome, seed in zip(outcomes, seeds, strict=True):
            self._seeds[id(outcome)] = seed

    def __call__(self, outcomes: Sequence[Any], seeds: Sequence[int | None]) -> None:
        records = []
        self.remember(outcomes, seeds)
        for outcome, seed in zip(outcomes, seeds, strict=True):
            n_bars = getattr(outcome, "n_bars", None)
            n_trades = getattr(outcome, "n_trades", None)
            records.append(
                TrialRecord(
                    trial_index=self._written + len(records),
                    params=dict(outcome.params),
                    score=float(outcome.score),
                    n_bars=int(n_bars) if n_bars is not None else None,
                    seed=seed,
                    n_trades=int(n_trades) if n_trades is not None else None,
                )
            )
        self._written += len(records)
        if self._ledger is None:
            return
        try:
            self._ledger.record_trials(self._run_id, records)
        except Exception as exc:  # the final write tries again
            _log.warning("lab.trials.record_failed", run_id=self._run_id, error=str(exc))

    def records(self, tuned: Any) -> tuple[list[TrialRecord], TrialMatrix | None]:
        """``trials_from_tuning(tuned)`` with the seed of each trial the
        sink saw (matched by identity, so a tuner's reordering is fine)."""
        trials, matrix = trials_from_tuning(tuned)
        outcomes = getattr(tuned, "trials", None)
        if outcomes is not None and len(outcomes) == len(trials):
            trials = [
                dataclasses.replace(t, seed=self._seeds.get(id(o)))
                for t, o in zip(trials, outcomes, strict=True)
            ]
        return trials, matrix

    def store(self, trials: list[TrialRecord], matrix: TrialMatrix | None) -> None:
        """Make ``trials`` the run's whole list in the ledger (each once)."""
        if self._ledger is not None:
            self._ledger.replace_trials(self._run_id, trials, matrix)


def _search_note(tuner: Any) -> str | None:
    """The tuner's plain note on its last search (``search_note``), if any."""
    note = getattr(tuner, "search_note", None)
    return note if isinstance(note, str) and note else None


def _winner_index(
    trials: Sequence[TrialRecord], best: Mapping[str, Any], score: float
) -> int | None:
    """The first scored trial with the tuner's best score whose params
    match the winner's (the winner may add pinned params), else the first
    with that score, else ``None``."""
    scored = [t for t in trials if t.status == "ok" and t.score == score]
    for t in scored:
        if all(best.get(k) == v for k, v in t.params.items()):
            return t.trial_index
    return scored[0].trial_index if scored else None
