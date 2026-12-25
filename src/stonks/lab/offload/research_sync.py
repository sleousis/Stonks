"""Research rows a remote lab worker gets and sends back (roadmap 14.9).

A lab worker on another machine never opens the server's state DB. It runs
each job on a scratch state DB and artifacts folder, and these rows travel
over the API instead:

- the **seed** the server hands out with a claimed job: the whole trial
  ledger (``lab_runs``, ``lab_trials``), so trial counts and the deflated
  Sharpe see every earlier trial (P2), and the active strategies with their
  artifact files, which ``pool_correlation`` compares a candidate against;
- the **delta** the worker sends back: the ledger rows, run results and
  trial matrices its job wrote, and the strategies it registered with their survival
  reports and artifact files.

Rows are plain dicts keyed by column name. An import writes only the
columns the target table has, so the two sides need the same migrations
for every column to arrive, never for the import to work.

The server decides what a worker's rows may say (:class:`WorkerUpload`):
every class is one of the server's own catalog, the runs belong to the job
and to the person who queued it, and a strategy comes along only when all
its saved files are JSON. A model saved in another format is loaded only on
the machine that fitted it, so such a strategy is left out and named in
:attr:`AppliedRows.left_out`.
"""

from __future__ import annotations

import base64
import shutil
import tempfile
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import BaseModel, Field

from stonks.app.errors import ConflictError, ValidationError
from stonks.core.paths import resolve_stored_path
from stonks.lab.trials import TRIALS_SUBDIR
from stonks.registry.ids import UnsafeStrategyId, check_name
from stonks.registry.store import FITTED_SUBDIR
from stonks.store.state import SqliteState

__all__ = [
    "AppliedRows",
    "ArtifactFile",
    "ResearchRows",
    "WorkerUpload",
    "apply_rows",
    "build_seed",
    "check_classes",
    "collect_delta",
]

#: Folders under the artifacts folder that hold an upload while it is applied.
STAGING_PREFIX = ".incoming-"


class ArtifactFile(BaseModel):
    #: Relative to the artifacts folder, ``/``-separated.
    path: str = Field(min_length=1, max_length=1024)
    content_b64: str


class ResearchRows(BaseModel):
    """Rows of the research tables plus the artifact files that go with them."""

    lab_runs: list[dict[str, Any]] = Field(default_factory=list)
    lab_trials: list[dict[str, Any]] = Field(default_factory=list)
    lab_run_results: list[dict[str, Any]] = Field(default_factory=list)
    strategies: list[dict[str, Any]] = Field(default_factory=list)
    survival_reports: list[dict[str, Any]] = Field(default_factory=list)
    files: list[ArtifactFile] = Field(default_factory=list)


@dataclass(frozen=True)
class AppliedRows:
    lab_runs: int
    lab_trials: int
    strategies: list[str]
    files: int
    #: Strategy ids and run ids whose fitted strategy was not taken, because
    #: a file of it is not JSON.
    left_out: frozenset[str] = frozenset()


@dataclass(frozen=True)
class WorkerUpload:
    """The job a remote worker's rows belong to, as the server knows it."""

    job_id: str
    #: Who queued the job (``lab_runs.started_by``).
    started_by: str | None = None


def check_classes(class_paths: Iterable[Any]) -> None:
    """``ValidationError`` unless every path names a strategy of this
    machine's catalog. Nothing is imported to find out."""
    from stonks.lab.catalog import strategy_catalog

    known = {f"{cls.__module__}:{cls.__name__}" for cls in strategy_catalog().values()}
    for class_path in class_paths:
        if class_path not in known:
            raise ValidationError(f"{class_path!r} is not a strategy of this server")


def _rows(state: SqliteState, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in state.sql(sql, list(params))]


def _bundle_dir(artifacts_dir: Path, stored: str) -> tuple[str, Path]:
    """``(name sent over the wire, folder on this machine)`` for a stored
    ``artifact_path`` (relative since TO-09, absolute on older rows)."""
    folder = resolve_stored_path(stored, artifacts_dir)
    if ".." in folder.relative_to(artifacts_dir).parts:
        raise ValidationError("a strategy's saved files are outside the artifacts folder")
    return folder.relative_to(artifacts_dir).as_posix(), folder


def _files_under(root: Path, prefix: str) -> list[ArtifactFile]:
    if not root.is_dir():
        return []
    return [
        ArtifactFile(
            path=f"{prefix}/{p.relative_to(root).as_posix()}",
            content_b64=base64.b64encode(p.read_bytes()).decode("ascii"),
        )
        for p in sorted(root.rglob("*"))
        if p.is_file()
    ]


def _strategy_rows(
    state: SqliteState, artifacts_dir: Path, rows: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[ArtifactFile]]:
    out: list[dict[str, Any]] = []
    files: list[ArtifactFile] = []
    for row in rows:
        row = dict(row)
        stored = row.get("artifact_path")
        if stored:
            name, folder = _bundle_dir(artifacts_dir, str(stored))
            row["artifact_path"] = name
            files.extend(_files_under(folder, name))
        out.append(row)
    return out, files


def build_seed(state: SqliteState, artifacts_dir: str | Path) -> ResearchRows:
    """What a remote worker needs before it runs a lab job (module doc)."""
    artifacts = Path(artifacts_dir)
    strategies, files = _strategy_rows(
        state, artifacts, _rows(state, "SELECT * FROM strategies WHERE status = 'active'")
    )
    return ResearchRows(
        lab_runs=_rows(state, "SELECT * FROM lab_runs ORDER BY started_at, id"),
        lab_trials=_rows(state, "SELECT * FROM lab_trials ORDER BY run_id, trial_index"),
        strategies=strategies,
        files=files,
    )


def collect_delta(
    state: SqliteState, artifacts_dir: str | Path, *, seed: ResearchRows
) -> ResearchRows:
    """Everything a job wrote to the scratch stores on top of ``seed``."""
    artifacts = Path(artifacts_dir)
    seeded_runs = {str(r["id"]) for r in seed.lab_runs}
    seeded_strategies = {str(r["id"]) for r in seed.strategies}
    runs = [r for r in _rows(state, "SELECT * FROM lab_runs") if str(r["id"]) not in seeded_runs]
    run_ids = {str(r["id"]) for r in runs}
    trials = [r for r in _rows(state, "SELECT * FROM lab_trials") if str(r["run_id"]) in run_ids]
    results = [
        r for r in _rows(state, "SELECT * FROM lab_run_results") if str(r["run_id"]) in run_ids
    ]
    new = [
        r for r in _rows(state, "SELECT * FROM strategies") if str(r["id"]) not in seeded_strategies
    ]
    strategies, files = _strategy_rows(state, artifacts, new)
    new_ids = {str(r["id"]) for r in strategies}
    reports = [
        {k: v for k, v in r.items() if k != "id"}
        for r in _rows(state, "SELECT * FROM survival_reports ORDER BY id")
        if str(r["strategy_id"]) in new_ids
    ]
    for run_id in sorted(run_ids):
        matrix = artifacts / TRIALS_SUBDIR / f"{run_id}.npz"
        if matrix.is_file():
            files.append(
                ArtifactFile(
                    path=f"{TRIALS_SUBDIR}/{run_id}.npz",
                    content_b64=base64.b64encode(matrix.read_bytes()).decode("ascii"),
                )
            )
        # a passing run nobody registered keeps its fitted strategy
        kept = f"{FITTED_SUBDIR}/{run_id}"
        files.extend(_files_under(artifacts / FITTED_SUBDIR / run_id, kept))
    return ResearchRows(
        lab_runs=runs,
        lab_trials=trials,
        lab_run_results=results,
        strategies=strategies,
        survival_reports=reports,
        files=files,
    )


def _columns(state: SqliteState, table: str) -> list[str]:
    return [str(r["name"]) for r in state.sql(f"PRAGMA table_info({table})")]


def _insert(state: SqliteState, table: str, row: dict[str, Any], *, or_ignore: bool) -> bool:
    known = _columns(state, table)
    cols = [c for c in known if c in row]
    if not cols:
        raise ValidationError(f"a {table} row has none of the table's columns")
    marks = ", ".join("?" * len(cols))
    verb = "INSERT OR IGNORE" if or_ignore else "INSERT"
    cur = state.execute(
        f"{verb} INTO {table} ({', '.join(cols)}) VALUES ({marks})", [row[c] for c in cols]
    )
    return cur.rowcount == 1


def _safe_relative(path: str) -> PurePosixPath:
    if "\\" in path or ":" in path:
        raise ValidationError(f"artifact path {path!r} is not a relative / path")
    rel = PurePosixPath(path)
    if rel.is_absolute() or not rel.parts or any(p in ("", ".", "..") for p in rel.parts):
        raise ValidationError(f"artifact path {path!r} leaves the artifacts folder")
    return rel


def apply_rows(
    state: SqliteState,
    artifacts_dir: str | Path,
    rows: ResearchRows,
    *,
    upload: WorkerUpload | None,
) -> AppliedRows:
    """Write ``rows`` into ``state`` and their files under ``artifacts_dir``.
    ``upload`` is set for rows a remote worker sent, which are checked (module
    doc). ``None``: they are the seed a worker loads from its server.

    Idempotent, so a retried upload changes nothing: ledger rows already
    there are skipped, and so is a strategy whose id exists with the same
    class (a different class under that id is a :class:`ConflictError`).
    Uploaded strategies are always ``shadow``; promotion stays with the
    governance path. A file is written only under the bundle of a strategy
    imported here, or as the trial matrix or the fitted strategy of a run in
    ``rows``, and trials only join a run in ``rows``.

    The files are decoded and stored in a staging folder first, so the
    transaction holds the write lock for row writes and renames only, never
    for a large upload (REQ-QUAL-RES-5)."""
    artifacts = Path(artifacts_dir)
    left_out: frozenset[str] = frozenset()
    if upload is not None:
        check_classes(s.get("class_path") for s in rows.strategies)
        check_classes(r.get("strategy_class") for r in rows.lab_runs)
        rows, left_out = _without_models(rows)
    with _staged(artifacts, rows.files) as staged:
        return _apply(state, artifacts, rows, staged, upload, left_out)


def _bundle_of(path: str) -> str | None:
    """The strategy id, or the run id of a kept strategy, whose bundle
    ``path`` is in. ``None`` for a trial matrix."""
    top, *inside = _safe_relative(path).parts
    if top == TRIALS_SUBDIR:
        return None
    return inside[0] if top == FITTED_SUBDIR and inside else top


def _without_models(rows: ResearchRows) -> tuple[ResearchRows, frozenset[str]]:
    """``rows`` without the strategies that have a file other than JSON, and
    their ids (the run id for one kept by its run)."""
    owners = {f.path: _bundle_of(f.path) for f in rows.files}
    left_out = frozenset(
        owner
        for path, owner in owners.items()
        if owner is not None and not path.lower().endswith(".json")
    )
    if not left_out:
        return rows, left_out
    kept = rows.model_copy(
        update={
            "strategies": [s for s in rows.strategies if str(s["id"]) not in left_out],
            "files": [f for f in rows.files if owners[f.path] not in left_out],
        }
    )
    return kept, left_out


@contextmanager
def _staged(artifacts: Path, files: Sequence[ArtifactFile]) -> Iterator[list[tuple[Path, Path]]]:
    """Each file's final path (relative) with its copy in a staging folder
    next to it, on the same disk. The folder is gone afterwards."""
    if not files:
        yield []
        return
    artifacts.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=artifacts))
    try:
        out = []
        for n, item in enumerate(files):
            rel = Path(*_safe_relative(item.path).parts)
            copy = folder / str(n)
            copy.write_bytes(base64.b64decode(item.content_b64, validate=True))
            out.append((rel, copy))
        yield out
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _apply(
    state: SqliteState,
    artifacts: Path,
    rows: ResearchRows,
    staged: Sequence[tuple[Path, Path]],
    upload: WorkerUpload | None,
    left_out: frozenset[str],
) -> AppliedRows:
    allowed: set[tuple[str, ...]] = set()
    written: list[str] = []
    runs = trials = 0
    added: set[str] = set()
    with state.transaction():
        for run in rows.lab_runs:
            if upload is not None:
                run = {**run, "job_id": upload.job_id, "started_by": upload.started_by}
            if _insert(state, "lab_runs", run, or_ignore=True):
                # only a run this upload adds may bring its trial matrix
                # and its fitted strategy
                runs += 1
                added.add(str(run["id"]))
                allowed.add((TRIALS_SUBDIR, f"{run['id']}.npz"))
                allowed.add((FITTED_SUBDIR, str(run["id"])))
        for trial in rows.lab_trials:
            if str(trial.get("run_id")) in added:
                trials += _insert(state, "lab_trials", trial, or_ignore=True)
        for outcome in rows.lab_run_results:
            if str(outcome.get("run_id")) in added:
                _insert(state, "lab_run_results", outcome, or_ignore=True)
        for strategy in rows.strategies:
            sid = str(strategy["id"])
            if upload is not None:  # sent by a worker: its id names a new folder here
                try:
                    check_name(sid)
                except UnsafeStrategyId as exc:
                    raise ValidationError(str(exc)) from None
            existing = state.sql("SELECT class_path FROM strategies WHERE id = ?", [sid])
            if existing:
                if existing[0]["class_path"] != strategy.get("class_path"):
                    raise ConflictError(f"strategy id {sid!r} is already registered")
                continue
            row = dict(strategy)
            if upload is not None:
                row["status"] = "shadow"
                # the server names the person from the job, never the worker
                row["created_by"] = "lab"
            stored = row.get("artifact_path")
            if stored:
                bundle = _safe_relative(str(stored)).parts
                if bundle != (sid,):
                    # a bundle is the strategy's own folder, never another
                    # strategy's (or the trial matrices)
                    raise ValidationError(f"strategy {sid!r} has artifact path {stored!r}")
                allowed.add(bundle)
            _insert(state, "strategies", row, or_ignore=False)
            written.append(sid)
            for report in rows.survival_reports:
                if str(report.get("strategy_id")) == sid:
                    _insert(
                        state,
                        "survival_reports",
                        {k: v for k, v in report.items() if k != "id"},
                        or_ignore=False,
                    )
        files = 0
        for rel, copy in staged:
            if not any(rel.parts[: len(prefix)] == prefix for prefix in allowed):
                continue  # a file of a skipped strategy, or one no row claims
            target = artifacts / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            copy.replace(target)
            files += 1
    return AppliedRows(
        lab_runs=runs, lab_trials=trials, strategies=written, files=files, left_out=left_out
    )
