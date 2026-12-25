"""Putting a finished lab run on trial without running it again
(REQ-LAB-XAREA-7).

A lab job that passes and was not asked to register keeps its fitted
strategy in ``<artifacts>/_fitted/<run id>``
(:meth:`~stonks.registry.store.StrategyRegistry.keep_fitted`). The job's
result holds the hash of those files, so only what the run saved can be
registered: :func:`register_run` checks the folder and the hash before
anything in it is loaded, as the registry does for a registered strategy.

P1 still holds. A strategy goes on trial only when its hypothesis and
premortem were written before the run, so nothing is kept for a run without
them, and the console offers a new run there.

The daily housekeeping removes a folder once its job is gone
(:func:`prune_fitted`).
"""

from __future__ import annotations

import shutil
import threading
from pathlib import Path
from typing import Any

from stonks.app.context import AppContext
from stonks.app.errors import ConflictError
from stonks.app.strategy_access import record_job_author
from stonks.lab.governance import hypothesis_problem
from stonks.logging import get_logger
from stonks.registry.store import FITTED_SUBDIR, ArtifactChangedError, StrategyRegistry

__all__ = [
    "LAB_ACTOR",
    "keep_fitted",
    "prune_fitted",
    "register_run",
    "registered_by_run",
    "registration_reason",
]

_log = get_logger("stonks.app.lab_register")

#: The actor of the ``status_changes`` row a lab registration writes.
LAB_ACTOR = "lab"

#: One registration at a time, so two clicks never register a run twice.
_registering = threading.Lock()


def registration_reason(run_id: str) -> str:
    """The ``status_changes`` reason of a lab registration (REQ-LAB-XAREA-1)."""
    return f"registered by lab run {run_id}"


def registered_by_run(state: Any, run_id: str) -> str | None:
    """The strategy ``run_id`` registered, at its end or later."""
    if not run_id:
        return None
    rows = state.sql(
        "SELECT strategy_id FROM status_changes WHERE kind = 'status' AND from_status IS NULL"
        " AND actor = ? AND reason = ? ORDER BY id LIMIT 1",
        [LAB_ACTOR, registration_reason(run_id)],
    )
    return str(rows[0]["strategy_id"]) if rows else None


def keep_fitted(
    registry: StrategyRegistry, result: Any, *, meta: dict[str, Any] | None = None
) -> str | None:
    """Keep the fitted strategy of a passing ``result``
    (:class:`~stonks.lab.runner.LabRunResult`) and return the hash of its
    files. ``meta`` is stored with it (the run's own by default). ``None``
    when the run may not go on trial as it is, or when the
    files could not be written: the run still finished."""
    if result.verdict != "pass" or not result.run_id:
        return None
    if hypothesis_problem(result.hypothesis, result.premortem) is not None:
        return None
    try:
        return registry.keep_fitted(
            result.run_id,
            result.strategy,
            list(result.survival_reports),
            meta=result.artifact_meta if meta is None else meta,
        )
    except Exception as exc:
        _log.warning(
            "lab.fitted_not_kept",
            run_id=result.run_id,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return None


def register_run(
    context: AppContext, *, job_id: str, run_id: str, class_path: str, verdict: str, sha256: Any
) -> str:
    """Put the strategy a finished run fitted on trial, and return its id.
    Registering the same run again returns the same strategy."""
    if verdict != "pass":
        raise ConflictError(
            "this run did not survive its robustness tests, so it cannot go on trial"
        )
    with _registering, context.state() as state:
        known = registered_by_run(state, run_id)
        if known is not None:
            return known
        if not isinstance(sha256, str):
            raise ConflictError(
                "this run did not keep its strategy, so it cannot go on trial as it is. Run it "
                "again with a hypothesis and a premortem"
            )
        registry = context.registry_on(state)
        try:
            strategy, reports, meta = registry.load_fitted(run_id, class_path, sha256)
        except (ArtifactChangedError, FileNotFoundError):
            raise ConflictError(
                "the strategy this run saved is gone or changed, so it was not put on trial. "
                "Run it again"
            ) from None
        strategy_id = registry.register(
            strategy, reports, meta=meta, actor=LAB_ACTOR, reason=registration_reason(run_id)
        )
        record_job_author(state, registry, job_id, [strategy_id])
        _remove(registry.fitted_dir / run_id)
    _log.info("lab.registered", run_id=run_id, strategy_id=strategy_id, verdict=verdict)
    return strategy_id


def prune_fitted(state: Any, artifacts_dir: str | Path) -> int:
    """Remove the kept strategies whose job is gone: nobody can open the
    result page that would register them. Returns how many."""
    folder = Path(artifacts_dir) / FITTED_SUBDIR
    if not folder.is_dir():
        return 0
    live = {
        str(r["id"])
        for r in state.sql("SELECT r.id FROM lab_runs r JOIN jobs j ON j.id = r.job_id")
    }
    gone = [p for p in folder.iterdir() if p.is_dir() and p.name not in live]
    return sum(_remove(p) for p in gone)


def _remove(folder: Path) -> bool:
    """Remove one kept strategy; a link is left alone, never followed."""
    if folder.is_symlink() or folder.is_junction():
        return False
    shutil.rmtree(folder, ignore_errors=True)
    return not folder.exists()
