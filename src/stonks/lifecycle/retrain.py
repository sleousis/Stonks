"""Scheduled retraining (roadmap 22.6).

:func:`retrain_models` refits every retrainable strategy (``retrainable``
on the strategy, see ``strategies.base``) of the configured statuses on
the trailing ``lookback_days`` up to ``as_of``, and records each fit as a
*candidate* version (``registry.versions``). Nothing here changes what
trades: the tick runs the candidate as a model book beside the live
version, and a swap goes through governance later.

- The params never change: a retrain refits the model the lab validated
  on newer data. A new param set is a new lab run and a new strategy id.
- Each fit runs in a process of its own (``lab.isolated.run_isolated``) on
  a read-only lake snapshot, as many at once as ``[lab.parallel]`` allows.
  A fit past ``fit_timeout_seconds`` is killed and its version recorded
  ``failed`` with "timed out" (P49, REQ-STRAT-MODEL-17).
- The data is the lab's: the dataset goes through ``prepare_dataset`` and
  the lab preflight. An error, a missing reference ticker or more than
  ``max_missing_share`` of the universe without bars fails the version with
  the preflight message, before any fit (REQ-STRAT-XA-8). The warnings of a
  fit that does run are kept in the version's ``meta.json``.
- One retrain per strategy at a time (``lifecycle.locks``): a strategy
  already being retrained is skipped (REQ-STRAT-LIM-5).
- The universe and interval come from the lab run's manifest in the
  artifact (``manifest.dataset``), else from the caller's universe. A lab
  run on a stored universe (``universe_id``) is refit on that universe's
  members over the new window, not on the tickers frozen in the manifest.
- A version's ``train_end`` is the last day the fit saw: the day before
  ``as_of``.
- A fit that raises is kept as a ``failed`` version with its error; the
  other strategies still refit.
- A strategy whose newest fit ended within ``min_days_between_fits`` days
  is skipped unless ``force`` is set, so a re-run on the same day does
  nothing.
- A candidate on trial is not replaced: until its test book has
  ``swap.min_days`` days the strategy is skipped unless ``force`` is set,
  so a weekly fit never throws a candidate away before the swap check can
  pass. A trial older than ``max_trial_days`` ends anyway.
- Each version records its lineage (REQ-STRAT-MODEL-16, P46): the data
  fingerprint of the dataset it trained on (``lab.manifest``) and the code
  identity of this process. The compact form is on the version row, the
  full fingerprint in its ``meta.json`` under ``lineage``. A fingerprint
  that cannot be read is left out with a warning, never failing the fit.
"""

from __future__ import annotations

import dataclasses
import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from stonks.core.interval import Interval
from stonks.core.progress import step
from stonks.ingest.redact import redact_secrets
from stonks.lab.dataset import LabDataset
from stonks.lab.isolated import TaskFailure, run_isolated
from stonks.lab.parallel import ParallelSettings, dataset_snapshot, planned_workers
from stonks.lab.preflight import PreflightError, PreflightReport, run_preflight
from stonks.lab.universe_data import prepare_dataset
from stonks.lifecycle.check import trial_days
from stonks.lifecycle.locks import claim_retrains
from stonks.lifecycle.settings import ModelLifecycleSettings
from stonks.logging import get_logger
from stonks.registry.artifact import ArtifactBundle
from stonks.registry.lineage import lineage_from_manifest
from stonks.registry.store import StrategyHandle, StrategyRegistry, _finite
from stonks.registry.versions import ModelVersionRegistry
from stonks.sandbox.base import SandboxTimeout
from stonks.sandbox.limits import run_deadline
from stonks.store.state import SqliteState
from stonks.strategies._wrapping import import_strategy_class
from stonks.strategies.base import strategy_data_tickers
from stonks.strategies.costs import bind_costs

if TYPE_CHECKING:
    from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.lifecycle.retrain")

#: What everyone reads when a refit failed. The raw error is kept on the
#: version for admins (REQ-STRAT-XC-2).
FIT_FAILED_MESSAGE = (
    "The refit failed, so the live model stays. Ask an admin to look at the details."
)
BUILD_FAILED_MESSAGE = "The strategy could not be built. Ask an admin to look at the details."

RetrainStatus = Literal["candidate", "failed", "skipped"]

#: Preflight warnings that mean the fit would train on partial data.
_MISSING_REFERENCE = "missing_reference_data"
_MISSING_DATA = "missing_data"
#: Extra seconds before a fit's process is killed, so a code strategy's own
#: sandbox worker is stopped by its deadline first and never left behind.
_KILL_GRACE_SECONDS = 5.0


def is_retrainable(strategy: Any) -> bool:
    """Whether scheduled retraining applies to ``strategy``."""
    return bool(getattr(strategy, "retrainable", False))


@dataclass(frozen=True)
class RetrainOutcome:
    strategy_id: str
    status: RetrainStatus
    version: int | None = None
    #: Why it was skipped or failed, in plain words. The raw error of a
    #: failed fit is on its version (``ModelVersion.error_detail``).
    detail: str | None = None
    train_start: date | None = None
    train_end: date | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "status": self.status,
            "version": self.version,
            "detail": self.detail,
            "train_start": None if self.train_start is None else self.train_start.isoformat(),
            "train_end": None if self.train_end is None else self.train_end.isoformat(),
        }


@dataclass(frozen=True)
class RetrainSummary:
    as_of: date
    outcomes: list[RetrainOutcome] = field(default_factory=list)

    def count(self, status: RetrainStatus) -> int:
        return sum(1 for o in self.outcomes if o.status == status)

    def as_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of.isoformat(),
            "candidates": self.count("candidate"),
            "failed": self.count("failed"),
            "skipped": self.count("skipped"),
            "outcomes": [o.as_dict() for o in self.outcomes],
        }


@dataclass(frozen=True)
class _FitTask:
    strategy_id: str
    class_path: str
    params: dict[str, Any]
    #: The lab dataset the fit trains on, with its lake detached.
    dataset: LabDataset
    out_dir: str
    version: int
    timeout: float
    #: The lab preflight's report, kept in the version's ``meta.json``.
    preflight: dict[str, Any] = field(default_factory=dict)
    #: The code identity and data fingerprint of the fit, manifest shaped
    #: (``registry.lineage``), kept in the version's ``meta.json``.
    provenance: dict[str, Any] = field(default_factory=dict)

    @property
    def start(self) -> date:
        return self.dataset.start

    @property
    def train_end(self) -> date:
        """The fit's last day: the day before ``as_of``."""
        return self.dataset.end - timedelta(days=1)


def retrain_models(
    state: SqliteState,
    lake: DuckDBLake,
    registry: StrategyRegistry,
    settings: ModelLifecycleSettings,
    *,
    as_of: date,
    universe: Sequence[str] = (),
    strategy_ids: Sequence[str] | None = None,
    force: bool = False,
    actor: str,
    parallel: ParallelSettings | None = None,
    max_workers: int | None = None,
    checkpoint: Callable[[], None] | None = None,
    process_setup: Callable[[], object] | None = None,
) -> RetrainSummary:
    """Refit and record a candidate per retrainable strategy (module doc).
    ``strategy_ids`` names strategies explicitly (any status but retired);
    a named one that cannot retrain is reported as skipped. ``KeyError``
    for an unknown id. ``process_setup`` (picklable) runs first in every
    fit's process, for example to make code strategies importable there."""
    versions = ModelVersionRegistry.on(registry)
    outcomes: list[RetrainOutcome] = []
    wanted: list[StrategyHandle] = []
    code: dict[str, Any] | None = None
    for handle, named in _targets(registry, settings, strategy_ids):
        skip = _skip_reason(state, handle, versions, settings, as_of, force=force, named=named)
        if skip == "":
            continue  # not retrainable and not asked for by name
        if skip is not None:
            outcomes.append(RetrainOutcome(handle.id, "skipped", detail=skip))
            continue
        wanted.append(handle)
    with claim_retrains(_scope(state), [h.id for h in wanted]) as claimed:
        tasks: list[_FitTask] = []
        for handle in wanted:
            if handle.id not in claimed:
                outcomes.append(
                    RetrainOutcome(handle.id, "skipped", detail="already being retrained")
                )
                continue
            if code is None:
                code = code_identity()
            planned = _plan_fit(lake, versions, handle, settings, as_of, universe, actor, code)
            if isinstance(planned, RetrainOutcome):
                outcomes.append(planned)
            else:
                tasks.append(planned)
        if tasks:
            results = _run_fits(lake, tasks, parallel, max_workers, checkpoint, process_setup)
            for task, result in zip(tasks, results, strict=True):
                outcomes.append(_record(versions, task, result, actor))
    order = {sid: i for i, sid in enumerate(strategy_ids or [])}
    outcomes.sort(key=lambda o: order.get(o.strategy_id, len(order)))
    summary = RetrainSummary(as_of=as_of, outcomes=outcomes)
    _log.info(
        "lifecycle.retrain.done",
        as_of=as_of.isoformat(),
        candidates=summary.count("candidate"),
        failed=summary.count("failed"),
        skipped=summary.count("skipped"),
    )
    return summary


def _scope(state: SqliteState) -> str:
    return str(getattr(state, "_path", None) or id(state))


# ---- targets ---------------------------------------------------------------------


def _targets(
    registry: StrategyRegistry,
    settings: ModelLifecycleSettings,
    strategy_ids: Sequence[str] | None,
) -> list[tuple[StrategyHandle, bool]]:
    handles = {h.id: h for h in registry.list_all()}
    if strategy_ids:
        missing = [sid for sid in strategy_ids if sid not in handles]
        if missing:
            raise KeyError(missing[0])
        return [(handles[sid], True) for sid in dict.fromkeys(strategy_ids)]
    wanted = set(settings.statuses)
    return [(h, False) for h in handles.values() if h.status in wanted]


def retrain_targets(
    registry: StrategyRegistry, settings: ModelLifecycleSettings, strategy_ids: Sequence[str] | None
) -> frozenset[str]:
    """The strategies a retrain request is about: the named ones, else every
    retrainable strategy of the configured statuses."""
    if strategy_ids:
        return frozenset(strategy_ids)
    found: set[str] = set()
    for handle, _named in _targets(registry, settings, None):
        try:
            probe = import_strategy_class(handle.class_path)(dict(handle.params))
        except Exception:
            found.add(handle.id)  # the retrain reports it as skipped
            continue
        if is_retrainable(probe):
            found.add(handle.id)
    return frozenset(found)


def _skip_reason(
    state: SqliteState,
    handle: StrategyHandle,
    versions: ModelVersionRegistry,
    settings: ModelLifecycleSettings,
    as_of: date,
    *,
    force: bool,
    named: bool,
) -> str | None:
    """``None`` to fit, ``""`` to leave out silently, else why it is skipped."""
    if handle.status == "retired":
        return "strategy is retired"
    try:
        probe = import_strategy_class(handle.class_path)(dict(handle.params))
    except Exception as exc:
        _log.warning(
            "lifecycle.retrain.build_failed",
            strategy_id=handle.id,
            error=f"{type(exc).__name__}: {exc}",
        )
        return BUILD_FAILED_MESSAGE
    if not is_retrainable(probe):
        return "strategy does not learn from data" if named else ""
    if force:
        return None
    ends = [v.train_end for v in versions.list(handle.id) if v.status != "failed" and v.train_end]
    # train_end is the day before the fit's as_of: count days between fits
    if ends and (as_of - max(ends)).days - 1 < settings.min_days_between_fits:
        return f"fitted up to {max(ends).isoformat()} already"
    return _on_trial(state, versions, handle.id, settings, as_of)


def _on_trial(
    state: SqliteState,
    versions: ModelVersionRegistry,
    strategy_id: str,
    settings: ModelLifecycleSettings,
    as_of: date,
) -> str | None:
    """Why a candidate still on trial keeps this fit from replacing it."""
    need = settings.swap.min_days
    for candidate in versions.candidates(strategy_id):
        # train_end is the day before the fit's as_of
        end = candidate.train_end
        if end is not None and (as_of - end).days - 1 >= settings.max_trial_days:
            continue
        days = trial_days(state, strategy_id, candidate.version)
        if days < need:
            return f"candidate v{candidate.version} is on trial: {days} of {need} test book days"
    return None


def _data_of(handle: StrategyHandle, fallback: Sequence[str]) -> tuple[list[str], str, str | None]:
    """The lab run's universe, interval and stored universe id from the
    artifact manifest, else ``fallback`` at the daily interval."""
    meta = _read_json(handle.artifact_path / "meta.json")
    # A lab bundle keeps them in its manifest, a swapped-in version bundle at
    # its top level (``_fit_one``).
    dataset = (meta.get("manifest") or {}).get("dataset") or meta
    universe = [str(t) for t in dataset.get("universe") or []]
    interval = str(dataset.get("interval") or Interval.DAY_1.code)
    raw_id = dataset.get("universe_id")
    universe_id = raw_id if isinstance(raw_id, str) and raw_id else None
    return (universe or list(fallback)), interval, universe_id


def _members(lake: DuckDBLake, universe_id: str, start: date, end: date) -> list[str] | None:
    """Members of the stored universe on any day of ``[start, end]`` (P14:
    names that left or died inside the window stay in), or ``None`` when
    the universe is unknown."""
    from stonks.lab.universe import resolve_window

    try:
        return resolve_window(lake, universe_id, start, end)
    except KeyError:
        return None


def _read_json(path: Path) -> dict[str, Any]:
    try:
        loaded = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


# ---- data ------------------------------------------------------------------------


def _plan_fit(
    lake: DuckDBLake,
    versions: ModelVersionRegistry,
    handle: StrategyHandle,
    settings: ModelLifecycleSettings,
    as_of: date,
    fallback: Sequence[str],
    actor: str,
    code: Mapping[str, Any] | None = None,
) -> _FitTask | RetrainOutcome:
    """The fit of ``handle``, or its outcome when there is nothing to fit
    on (skipped) or the data does not pass the preflight (failed)."""
    start = as_of - timedelta(days=settings.lookback_days)
    universe, interval, universe_id = _data_of(handle, fallback)
    if universe_id is not None:
        members = _members(lake, universe_id, start, as_of)
        if members is None:
            return RetrainOutcome(
                handle.id, "skipped", detail=f"stored universe {universe_id!r} is unknown"
            )
        universe = members
    if not universe:
        return RetrainOutcome(handle.id, "skipped", detail="no universe to fit on")
    version, _rel, folder = versions.next_version(handle.id)
    dataset = LabDataset(
        lake=lake,
        universe=list(universe),
        start=start,
        end=as_of,
        interval=Interval.parse(interval),
        train_end=as_of - timedelta(days=1),
        universe_id=universe_id,
    )
    task = _FitTask(
        strategy_id=handle.id,
        class_path=handle.class_path,
        params=dict(handle.params),
        dataset=dataclasses.replace(dataset, lake=None),  # type: ignore[arg-type]
        out_dir=str(folder),
        version=version,
        timeout=settings.fit_timeout_seconds,
    )
    try:
        strategy = import_strategy_class(handle.class_path)(dict(handle.params))
        dataset = dataset.with_references(strategy_data_tickers(strategy))
        dataset, _ = prepare_dataset(dataset, strategy=strategy)
        report = run_preflight(dataset, strategy)
        _refuse_partial_data(report, dataset, settings.max_missing_share)
    except PreflightError as exc:
        return _record(versions, task, {"ok": False, "plain": str(exc)}, actor)
    except Exception as exc:  # data nobody could check is never fitted on silently
        error = f"the data could not be checked: {type(exc).__name__}: {exc}"
        return _record(versions, task, {"ok": False, "error": error}, actor)
    return dataclasses.replace(
        task,
        dataset=dataclasses.replace(dataset, lake=None),  # type: ignore[arg-type]
        preflight=report.to_dict(),
        provenance={**(code or {}), "data_fingerprint": _fingerprint(dataset, strategy, handle)},
    )


def code_identity() -> dict[str, Any]:
    """The code this process fits with, manifest shaped: git sha and
    dirty flag, source hash, Stonks version and the ``uv.lock`` hash."""
    from stonks import __version__
    from stonks.code_identity import source_hash
    from stonks.lab.manifest import git_info, library_versions

    try:
        source: str | None = source_hash()
    except OSError as exc:
        _log.warning("lifecycle.retrain.source_hash_failed", error=str(exc))
        source = None
    return {
        **git_info(),
        "source_hash": source,
        "stonks_version": __version__,
        "libraries": {"uv.lock": library_versions().get("uv.lock")},
    }


def _fingerprint(dataset: LabDataset, strategy: Any, handle: StrategyHandle) -> Any:
    """The data fingerprint of the fit's dataset, ``None`` when it cannot
    be read (logged: a fit never fails on its record)."""
    from stonks.lab.manifest import data_fingerprint, strategy_data_tables

    try:
        return data_fingerprint(dataset, strategy_data_tables(strategy, dict(handle.params)))
    except Exception as exc:
        _log.warning("lifecycle.retrain.fingerprint_failed", strategy_id=handle.id, error=str(exc))
        return None


def _refuse_partial_data(
    report: PreflightReport, dataset: LabDataset, max_missing_share: float
) -> None:
    """Raise :class:`PreflightError` on the report's errors and on the
    warnings that mean missing data (module doc)."""
    fatal = list(report.errors)
    for issue in report.warnings:
        missing = len(issue.details.get("tickers") or ())
        if issue.code == _MISSING_REFERENCE or (
            issue.code == _MISSING_DATA and missing > max_missing_share * len(dataset.universe)
        ):
            fatal.append(dataclasses.replace(issue, severity="error"))
    if fatal:
        raise PreflightError(PreflightReport(fatal))


# ---- fitting ---------------------------------------------------------------------


def _run_fits(
    lake: DuckDBLake,
    tasks: list[_FitTask],
    parallel: ParallelSettings | None,
    max_workers: int | None,
    checkpoint: Callable[[], None] | None,
    process_setup: Callable[[], object] | None,
) -> list[dict[str, Any]]:
    """Each task's result, a timeout or a dead process included."""
    base = LabDataset(
        lake=lake,
        universe=sorted({t for task in tasks for t in task.dataset.universe}),
        start=min(t.start for t in tasks),
        end=max(t.dataset.end for t in tasks),
    )
    extra = sorted({t for task in tasks for t in task.dataset.reference_tickers})
    with (
        dataset_snapshot(base, extra) as shipped,
        step("models", "Retraining", total=len(tasks), unit="model") as counted,
    ):
        results = run_isolated(
            _fit_one,
            tasks,
            setup=_open_process,
            payload=(shipped, process_setup),
            timeout=tasks[0].timeout + _KILL_GRACE_SECONDS,
            max_workers=planned_workers(len(tasks), max_workers=max_workers, settings=parallel),
            blas_threads=parallel.blas_threads if parallel is not None else 1,
            checkpoint=checkpoint,
            on_done=lambda _index: counted.advance(),
        )
    return [_result(task, r) for task, r in zip(tasks, results, strict=True)]


def _result(task: _FitTask, result: dict[str, Any] | TaskFailure) -> dict[str, Any]:
    if not isinstance(result, TaskFailure):
        return result
    # a killed process leaves its half-written artifact behind
    shutil.rmtree(task.out_dir, ignore_errors=True)
    if result.kind == "timeout":
        return {"ok": False, "plain": _timed_out(task.timeout)}
    return {"ok": False, "error": result.message}


def _timed_out(seconds: float) -> str:
    span = f"{seconds / 60:g} minutes" if seconds >= 60 else f"{seconds:g} seconds"
    return f"timed out: the fit passed its limit of {span} and was stopped"


def _open_process(payload: tuple[Any, Callable[[], object] | None]) -> Any:
    """In a fit's process: its own read-only connection to the snapshot."""
    shipped, process_setup = payload
    if process_setup is not None:
        process_setup()
    return shipped.open().lake


def _fit_one(lake: DuckDBLake, task: _FitTask) -> dict[str, Any]:
    """Fit one strategy and save it as a bundle in ``task.out_dir``. Never
    raises: a failure comes back as ``{"ok": False, "error": ...}`` with the
    raw error, or ``"plain"`` with a sentence Stonks wrote for everyone."""
    out = Path(task.out_dir)
    try:
        with run_deadline(task.timeout):
            strategy = import_strategy_class(task.class_path)(dict(task.params))
            dataset = dataclasses.replace(task.dataset, lake=lake)
            bind_costs(strategy, dataset.costs)
            strategy.fit(dataset)
            out.mkdir(parents=True, exist_ok=True)
            strategy.save(out)
        ArtifactBundle(
            path=out,
            class_path=task.class_path,
            params=dict(getattr(strategy, "params", task.params)),
            meta={
                "model_version": task.version,
                "train_window": [task.start.isoformat(), task.train_end.isoformat()],
                "universe": list(dataset.universe),
                "universe_id": dataset.universe_id,
                "interval": dataset.interval.code,
                "preflight": task.preflight,
                "lineage": task.provenance,
            },
        ).save()
        return {"ok": True, "fit": _fit_summary(strategy)}
    except SandboxTimeout as exc:
        shutil.rmtree(out, ignore_errors=True)
        return {"ok": False, "plain": f"timed out: {exc}"}
    except Exception as exc:
        shutil.rmtree(out, ignore_errors=True)
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _fit_summary(strategy: Any) -> dict[str, Any]:
    """The strategy's ``fitted_state`` (method or attribute) as plain JSON."""
    state = getattr(strategy, "fitted_state", None)
    try:
        value = state() if callable(state) else state
    except Exception:
        return {}
    if not isinstance(value, Mapping):
        return {}
    return json.loads(json.dumps(_finite(dict(value)), default=str))


def _record(
    versions: ModelVersionRegistry, task: _FitTask, result: Mapping[str, Any], actor: str
) -> RetrainOutcome:
    rel = f"{task.strategy_id}/versions/v{task.version}"
    log = _log.bind(strategy_id=task.strategy_id, version=task.version)
    if result.get("ok"):
        versions.add_candidate(
            task.strategy_id,
            task.version,
            rel,
            train_start=task.start,
            train_end=task.train_end,
            fit=result.get("fit") or {},
            actor=actor,
            lineage=lineage_from_manifest(task.provenance),
        )
        log.info("lifecycle.retrain.candidate")
        status: RetrainStatus = "candidate"
        detail = None
    else:
        # A check or a time limit of ours already says why in plain words.
        plain = result.get("plain")
        raw = str(plain or result.get("error") or "fit failed")
        detail = redact_secrets(str(plain)) if plain else FIT_FAILED_MESSAGE
        versions.record_failure(
            task.strategy_id,
            task.version,
            rel,
            train_start=task.start,
            train_end=task.train_end,
            error=detail,
            error_detail=redact_secrets(raw),
            actor=actor,
        )
        log.warning("lifecycle.retrain.failed", error=redact_secrets(raw))
        status = "failed"
    return RetrainOutcome(
        task.strategy_id,
        status,
        version=task.version,
        detail=detail,
        train_start=task.start,
        train_end=task.train_end,
    )
