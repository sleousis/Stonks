"""Off-machine backups: push, status, health and the restore drill
(REQ-OPS-BAK-13, REQ-OPS-BAK-17, REQ-QUAL-PORT-5).

- :func:`push_offsite` sends the newest local backup (already verified
  when it was made, checked again here) to ``[backup.offsite]``, then
  prunes the bucket by its own retention. The scheduled ``offsite_backup``
  job runs it each night after the ``backup`` job.
- Every push writes ``<backups>/offsite/status.json``: the newest copy in
  the bucket and the last error. :func:`offsite_health` reads only that
  file, so ``stonks health`` never waits on the network.
- :func:`run_restore_drill` downloads a copy, opens it with the backup
  key, verifies it, restores it into a scratch folder with migrations and
  checks the row counts. It times itself against the recovery time
  objective and appends the result to ``<backups>/offsite/drills.jsonl``.

Recovery targets: ``rpo_hours`` (24, one nightly backup) and
``rto_hours`` (4). ``docs/operations.md`` states them.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from stonks.logging import get_logger
from stonks.ops.backup import (
    BackupError,
    BackupTarget,
    DataPaths,
    configured_target,
    expired_backups,
    verify_backup,
)
from stonks.ops.config import OffsiteConfig
from stonks.ops.offsite import scratch
from stonks.ops.offsite.store import ObjectStoreError, open_store
from stonks.ops.offsite.target import OffsiteTarget
from stonks.security.file_crypto import FileCryptoError, backup_keyring_from_env

_log = get_logger("stonks.ops.offsite")

STATUS_FILE = "status.json"
DRILLS_FILE = "drills.jsonl"


class OffsiteError(RuntimeError):
    """An off-machine backup step failed. The local backups are untouched."""


@dataclass
class OffsiteStatus:
    """What the last pushes and drills found (``status.json``)."""

    #: The newest backup in the bucket after the last good push.
    newest_id: str | None = None
    newest_created_at: str | None = None
    last_push_at: str | None = None
    last_attempt_at: str | None = None
    #: The last push's error, cleared by a good push.
    last_error: str | None = None
    last_drill_at: str | None = None
    last_drill_ok: bool | None = None
    #: The newest upload is locked against deletion until then
    #: (``lock_days``, REQ-OPS-BAK-15). ``None``: no lock.
    locked_until: str | None = None

    @property
    def newest_time(self) -> datetime | None:
        return _parse(self.newest_created_at)


@dataclass(frozen=True)
class PushResult:
    backup_id: str
    #: ``False`` when the bucket already held it.
    uploaded: bool
    pruned: list[str]
    where: str
    #: Copies the retention rules would prune but that are still under
    #: their Object Lock (REQ-OPS-BAK-15); a later push removes them.
    kept_locked: list[str] = field(default_factory=list)


@dataclass
class DrillResult:
    backup_id: str
    started_at: str
    ok: bool
    #: Seconds per step: download (with decrypt and unpack), verify, restore, check.
    steps: dict[str, float]
    duration_seconds: float
    rto_hours: float
    #: Age of the restored backup when the drill started, against the RPO.
    backup_age_hours: float
    rpo_hours: float
    problems: list[str] = field(default_factory=list)
    #: The restored data folder, kept only with ``keep=True``.
    data_dir: str | None = None
    #: Where the drill restored from: ``offsite`` (the bucket) or ``local``
    #: (the newest local backup, while ``[backup.offsite]`` is off).
    source: str = "offsite"

    @property
    def within_rto(self) -> bool:
        return self.duration_seconds <= self.rto_hours * 3600


# ---- wiring -------------------------------------------------------------------------


def offsite_dir(settings: Any) -> Path:
    """``<local backups>/offsite``: the status file and the drill log."""
    return configured_target(settings).root / "offsite"


def work_dir(settings: Any) -> Path:
    """Where copies are sealed and drills work: ``[backup.offsite] work_dir``,
    else beside the backups, on a disk that holds one already."""
    return _config(settings).work_dir or offsite_dir(settings) / "work"


def _config(settings: Any) -> OffsiteConfig:
    return settings.backup.offsite


def offsite_target(
    settings: Any, environ: Mapping[str, str] | None = None, *, need_key: bool = True
) -> OffsiteTarget:
    """The configured bucket as a backup target. Secrets come from
    ``environ`` (default ``os.environ``) only."""
    cfg = _config(settings)
    if not cfg.enabled:
        raise OffsiteError(
            "off-machine backup is off: set [backup.offsite] enabled = true (docs/operations.md)"
        )
    env = os.environ if environ is None else environ
    try:
        store = open_store(cfg, env)
        ring = backup_keyring_from_env(env) if need_key else None
    except (ObjectStoreError, FileCryptoError) as exc:
        raise OffsiteError(str(exc)) from exc
    return OffsiteTarget(
        store,
        prefix=cfg.prefix,
        keyring=ring,
        workdir=work_dir(settings),
        margin_pct=settings.backup.space_margin_pct,
    )


# ---- status -------------------------------------------------------------------------


def read_status(settings: Any) -> OffsiteStatus:
    path = offsite_dir(settings) / STATUS_FILE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return OffsiteStatus()
    known = set(OffsiteStatus.__dataclass_fields__)
    return OffsiteStatus(**{k: v for k, v in raw.items() if k in known})


def _write_status(settings: Any, status: OffsiteStatus) -> None:
    folder = offsite_dir(settings)
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f"{STATUS_FILE}.tmp"
    tmp.write_text(json.dumps(asdict(status), indent=2), encoding="utf-8")
    os.replace(tmp, folder / STATUS_FILE)


def _parse(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _now(now: datetime | None) -> datetime:
    return (now or datetime.now(UTC)).astimezone(UTC)


# ---- push ---------------------------------------------------------------------------


def push_offsite(
    settings: Any,
    *,
    backup_id: str | None = None,
    environ: Mapping[str, str] | None = None,
    now: datetime | None = None,
    target: OffsiteTarget | None = None,
) -> PushResult:
    """Send the newest local backup (or ``backup_id``) to the bucket unless
    it is there already, then prune the bucket. Any failure is written to
    the status file and raised as :class:`OffsiteError`."""
    at = _now(now)
    status = read_status(settings)
    status.last_attempt_at = at.isoformat()
    try:
        result = _push(settings, backup_id, environ, target, at)
    except Exception as exc:  # whatever it was, the status file says so
        known = isinstance(exc, (OffsiteError, BackupError, OSError))
        problem = str(exc) if known else f"{type(exc).__name__}: {exc}"
        status.last_error = problem
        _write_status(settings, status)
        _log.error("offsite.push_failed", error=problem)
        raise OffsiteError(problem) from exc
    remote, push = result
    status.last_error = None
    status.last_push_at = at.isoformat()
    if remote:
        status.newest_id = remote[0].id
        status.newest_created_at = remote[0].created_at.isoformat()
    lock_days = _config(settings).lock_days
    if push.uploaded:
        status.locked_until = (at + timedelta(days=lock_days)).isoformat() if lock_days else None
    _write_status(settings, status)
    _log.info(
        "offsite.pushed",
        backup_id=push.backup_id,
        uploaded=push.uploaded,
        pruned=push.pruned,
    )
    return push


def _push(
    settings: Any,
    backup_id: str | None,
    environ: Mapping[str, str] | None,
    target: OffsiteTarget | None,
    at: datetime,
) -> tuple[list[Any], PushResult]:
    remote_target = target or offsite_target(settings, environ)
    local = configured_target(settings)
    refs = local.list()
    if backup_id is None:
        if not refs:
            raise OffsiteError(f"no local backup under {local.root} to send")
        backup_id = refs[0].id
    path = local.fetch(backup_id)
    remote_ids = {r.id for r in remote_target.list()}
    uploaded = False
    if backup_id not in remote_ids:
        report = verify_backup(path)
        if not report.ok:
            raise OffsiteError(
                f"local backup {backup_id} failed verification, not sent: "
                + "; ".join(report.problems[:5])
            )
        remote_target.put(path)
        uploaded = True
    cfg = _config(settings)
    pruned: list[str] = []
    kept: list[str] = []
    for old in expired_backups(remote_target.list(), cfg.retention):
        if old.id == backup_id:
            continue
        if cfg.lock_days and old.created_at > at - timedelta(days=cfg.lock_days):
            kept.append(old.id)  # still locked: the bucket would refuse
            continue
        try:
            remote_target.delete(old.id)
        except BackupError:
            if not cfg.lock_days:
                raise
            kept.append(old.id)  # uploaded later than it was made: still locked
            continue
        pruned.append(old.id)
    remote = remote_target.list()
    return remote, PushResult(
        backup_id=backup_id,
        uploaded=uploaded,
        pruned=pruned,
        where=remote_target.store.describe(),
        kept_locked=kept,
    )


# ---- health -------------------------------------------------------------------------


@dataclass(frozen=True)
class OffsiteHealth:
    ok: bool
    detail: str
    #: Age of the newest copy in the bucket, ``None`` when there is none.
    age_hours: float | None
    #: The newest copy's id, ``None`` when there is none.
    newest_id: str | None = None


def offsite_health(settings: Any, *, now: datetime | None = None) -> OffsiteHealth:
    """Fails when off-machine backup is on and the newest copy in the
    bucket is older than ``stale_hours`` (48), or there is none yet."""
    cfg = _config(settings)
    if not cfg.enabled:
        return OffsiteHealth(True, "off ([backup.offsite] enabled = false)", None)
    status = read_status(settings)
    newest = status.newest_time
    error = f"; last push failed: {status.last_error}" if status.last_error else ""
    if newest is None:
        return OffsiteHealth(False, f"no off-machine backup yet{error}", None)
    age = max(0.0, (_now(now) - newest).total_seconds() / 3600)
    detail = (
        f"newest off-machine backup {status.newest_id} is {age:.1f}h old "
        f"(RPO {cfg.rpo_hours:g}h, fails after {cfg.stale_hours:g}h){error}"
    )
    return OffsiteHealth(age <= cfg.stale_hours, detail, age, status.newest_id)


# ---- restore drill ------------------------------------------------------------------


def run_restore_drill(
    settings: Any,
    *,
    backup_id: str | None = None,
    environ: Mapping[str, str] | None = None,
    workdir: Path | None = None,
    keep: bool = False,
    now: datetime | None = None,
    target: BackupTarget | None = None,
    clock: Callable[[], float] = time.monotonic,
    source: str = "offsite",
) -> DrillResult:
    """Restore a copy from the bucket (or ``target``) into a scratch folder
    and check it, timed against the RTO. The check fails when the state DB
    is missing, empty or short of rows. Never touches the live data, and
    the scratch folder is deleted afterwards unless ``keep``. The result is
    appended to the drill log and the status file, also when it fails."""
    from stonks.ops.disaster import Snapshot, check_restored, expected_counts
    from stonks.ops.restore import RestoreError, restore_backup

    cfg = _config(settings)
    started = _now(now)
    begin = clock()
    steps: dict[str, float] = {}
    problems: list[str] = []
    chosen = backup_id or "unknown"
    age_hours = 0.0
    drill_dir: Path | None = None
    try:
        # Always a new folder of its own: cleaning up never touches anything else.
        drill_dir = scratch.work_folder(
            Path(workdir) if workdir is not None else work_dir(settings),
            scratch.DRILL_KEPT if keep else scratch.DRILL,
        )
        remote = target or offsite_target(settings, environ)
        refs = remote.list()
        if backup_id is None:
            if not refs:
                raise OffsiteError("the bucket holds no backup to restore")
            chosen = refs[0].id
        ref = next((r for r in refs if r.id == chosen), None)
        if ref is None:
            raise OffsiteError(f"the bucket holds no backup {chosen}")
        age_hours = max(0.0, (started - ref.created_at).total_seconds() / 3600)
        t = clock()
        folder = remote.fetch(chosen, drill_dir / "dl")
        steps["download"] = clock() - t
        t = clock()
        report = verify_backup(folder)
        steps["verify"] = clock() - t
        if not report.ok:
            raise OffsiteError("verification failed: " + "; ".join(report.problems[:5]))
        expected = expected_counts(Snapshot("app_backup", folder))
        data_dir = drill_dir / "data"
        # A restore writes plain copies, also of files the backup only links.
        scratch.require_room(
            drill_dir,
            scratch.tree_size(folder),
            "run the restore drill",
            margin_pct=settings.backup.space_margin_pct,
        )
        t = clock()
        restore_backup(folder, DataPaths.under(data_dir))
        steps["restore"] = clock() - t
        t = clock()
        problems.extend(check_restored(data_dir, expected))
        steps["check"] = clock() - t
    except (OffsiteError, BackupError, RestoreError, OSError) as exc:
        problems.append(str(exc))
    except Exception as exc:  # the drill records any failure, it never dies silently
        problems.append(f"{type(exc).__name__}: {exc}")
    finally:
        if drill_dir is not None and not keep:
            shutil.rmtree(drill_dir, ignore_errors=True)
    duration = clock() - begin
    result = DrillResult(
        backup_id=chosen,
        started_at=started.isoformat(),
        ok=False,
        steps={k: round(v, 3) for k, v in steps.items()},
        duration_seconds=round(duration, 3),
        rto_hours=cfg.rto_hours,
        backup_age_hours=round(age_hours, 2),
        rpo_hours=cfg.rpo_hours,
        problems=problems,
        data_dir=(
            str(drill_dir / "data")
            if keep and drill_dir is not None and (drill_dir / "data").is_dir()
            else None
        ),
        source=source,
    )
    if not result.within_rto:
        problems.append(
            f"the drill took {duration / 3600:.2f}h, longer than the RTO of {cfg.rto_hours:g}h"
        )
    result.ok = not problems
    _record_drill(settings, result)
    return result


def run_local_restore_drill(
    settings: Any,
    *,
    backup_id: str | None = None,
    workdir: Path | None = None,
    keep: bool = False,
    now: datetime | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> DrillResult:
    """The restore drill from the newest local backup, for an install with
    no bucket (REQ-OPS-BAK-12). The same checks, log and schedule as the
    drill from the bucket."""
    return run_restore_drill(
        settings,
        backup_id=backup_id,
        workdir=workdir,
        keep=keep,
        now=now,
        target=configured_target(settings),
        clock=clock,
        source="local",
    )


def _record_drill(settings: Any, result: DrillResult) -> None:
    folder = offsite_dir(settings)
    folder.mkdir(parents=True, exist_ok=True)
    line = {**asdict(result), "within_rto": result.within_rto}
    with open(folder / DRILLS_FILE, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(line) + "\n")
    status = read_status(settings)
    status.last_drill_at = result.started_at
    status.last_drill_ok = result.ok
    _write_status(settings, status)
    _log.info(
        "offsite.drill",
        backup_id=result.backup_id,
        ok=result.ok,
        duration_seconds=result.duration_seconds,
        problems=result.problems[:5],
    )


def read_drills(settings: Any, *, limit: int = 12) -> list[dict[str, Any]]:
    """The newest drill results first."""
    path = offsite_dir(settings) / DRILLS_FILE
    rows: list[dict[str, Any]] = []
    with contextlib.suppress(OSError):
        for line in path.read_text(encoding="utf-8").splitlines():
            with contextlib.suppress(ValueError):
                rows.append(json.loads(line))
    return list(reversed(rows))[:limit]


def drill_due(settings: Any, *, now: datetime | None = None) -> bool:
    """True when no drill ran in the last ``drill_every_days``."""
    last = _parse(read_status(settings).last_drill_at)
    if last is None:
        return True
    return (_now(now) - last).total_seconds() >= _config(settings).drill_every_days * 86400
