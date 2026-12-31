"""Operator commands for backups: ``python -m stonks.ops <command>``.

``app`` is a Typer app; the main CLI mounts it as ``stonks backup``
(``stonks backup backup|verify|restore|list|prune``).
Store paths come from the usual settings (``config/default.toml``,
``STONKS_DATA_DIR``); backups go to ``[backup].dir`` or, by default, a
``backups`` folder next to the lake.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, NoReturn

import typer

from stonks.cli_common import JSON_FLAG, print_json
from stonks.ops.audit import PRUNE_REASON, BackupAction, Outcome, audit_backup, state_at
from stonks.ops.backup import (
    BackupError,
    DataPaths,
    LocalFilesystemTarget,
    configured_target,
    expired_backups,
    run_configured_backup,
    sweep_deleted,
    verify_backup,
)
from stonks.ops.restore import RestoreError, restore_backup
from stonks.ops.upgrade_hold import held_for_upgrades

app = typer.Typer(help="Backups of the lake, state DB and artifacts.", no_args_is_help=True)

_CONFIG = typer.Option(None, "--config", help="settings TOML (default config/default.toml)")
_DEST = typer.Option(
    None, "--dest", help="backup folder (default \\[backup].dir or <lake dir>/backups)"
)
_DATA_DIR = typer.Option(
    None, "--data-dir", help="restore into this folder instead of the configured paths"
)
_UNDO_DIR = typer.Option(
    None, "--data-dir", help="the folder of the unfinished restore instead of the configured paths"
)
_FORCE = typer.Option(
    False, "--force", help="move existing data aside (never deleted) and restore over it"
)


def _settings(config: Path | None):
    from stonks.cli_data_folder import say_data_folder
    from stonks.config import configured_secrets, load_settings
    from stonks.env_secrets import load_env
    from stonks.logging import configure_logging

    load_env()
    settings = load_settings(config)
    configure_logging(level=settings.logging.level, secrets=configured_secrets(settings))
    say_data_folder(settings)
    return settings


def _target(settings, dest: Path | None) -> LocalFilesystemTarget:
    return configured_target(settings, dest)


def _resolve(target: LocalFilesystemTarget, backup: str) -> Path:
    path = Path(backup)
    if path.is_dir():
        return path
    return target.fetch(backup)


def _cli_actor() -> str:
    """``cli:<os user>``: who this command is audited under."""
    from stonks.cli_common import shell_actor_name

    return shell_actor_name()


def _audit(
    settings: Any,
    action: BackupAction,
    backup_id: str | None,
    outcome: Outcome,
    **details: Any,
) -> None:
    """REQ-OPS-BAK-20: one ``audit_log`` row in the configured state DB."""
    audit_backup(
        state_at(settings.state.path),
        actor=_cli_actor(),
        action=action,
        backup_id=backup_id,
        outcome=outcome,
        details=details,
    )


_REASON = typer.Option(
    None, "--reason", help="why, kept in the audit log (asked for at a terminal)"
)
_KEEP_PURGED_CHATS = typer.Option(
    False,
    "--keep-purged-chats",
    help="bring back assistant chats purged after the backup (they are purged again otherwise)",
)


def _restore_reason(reason: str | None) -> str:
    """The reason for a restore. At a terminal it is asked for. Without one
    (the deployer's rollback runs an older or newer release's command) the
    restore still goes on, and the row says nobody gave a reason: the way
    back to a working app must not stop on a missing option."""
    from stonks.cli_common import interactive, typed_phrase

    given = (reason or "").strip()
    if not given and interactive():
        question = "Why do you restore this backup?"
        given = typed_phrase(question, unchanged="nothing was restored").strip()
    return given or "none given (restore from a script)"


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


_SERVER = typer.Option(
    None,
    "--server",
    help="ask the running API at this URL to take the backup (it holds the lake); "
    "uses STONKS_CLI_TOKEN (STONKS_API_TOKEN until the next release)",
)


def _server_client(url: str, token: str | None):
    from stonks.scheduling.api_client import SchedulerApiClient

    return SchedulerApiClient(url, token=token)


def _server_backup(url: str, reason: str) -> None:
    from stonks.auth.client_token import client_token
    from stonks.ops.server_backup import request_server_backup

    token = client_token()
    if token is None:
        _fail("backup failed: --server needs STONKS_CLI_TOKEN (an admin's personal API token)")
    try:
        client = _server_client(url, token)
    except ValueError as exc:
        _fail(f"backup failed: {exc}")
    try:
        result = request_server_backup(client, reason=reason)
    except BackupError as exc:
        _fail(f"backup failed: {exc}")
    finally:
        client.close()
    typer.echo(f"backup {result.backup_id} written by the server (job {result.job_id})")
    for old in result.pruned:
        typer.echo(f"pruned {old}")


@app.command()
def backup(
    dest: Path | None = _DEST,
    no_prune: bool = typer.Option(False, "--no-prune", help="keep every older backup"),
    server: str | None = _SERVER,
    reason: str | None = typer.Option(None, "--reason", help="why, kept in the audit log"),
    config: Path | None = _CONFIG,
) -> None:
    """Take a consistent backup, verify it, then apply the retention policy.

    With ``--server`` the running API takes it through its own lake
    connection (``[backup]`` settings of the server apply), so nothing has
    to stop."""
    from stonks.cli_common import NO_REASON

    why = (reason or "").strip() or NO_REASON
    if server:
        if dest is not None or no_prune:
            raise typer.BadParameter(
                "--dest and --no-prune apply to a local backup only, not with --server"
            )
        _server_backup(server, why)
        return
    settings = _settings(config)
    target = _target(settings, dest)
    try:
        result = run_configured_backup(settings, dest=dest, prune=not no_prune)
    except BackupError as exc:
        _audit(settings, "backup.create", None, "failed", error=str(exc), reason=why)
        _fail(f"backup failed: {exc}")
    _audit(
        settings,
        "backup.create",
        result.ref.id,
        "succeeded",
        pruned=result.pruned,
        reason=why,
    )
    typer.echo(f"backup {result.ref.id} written to {target.root / result.ref.id}")
    for old in result.pruned:
        _audit(settings, "backup.prune", old, "succeeded", kept=result.ref.id, reason=PRUNE_REASON)
        typer.echo(f"pruned {old}")
    if not no_prune:
        # The backup is done. This process ends now, so it removes the files itself.
        sweep_deleted(target.root)


@app.command()
def verify(
    backup: str = typer.Argument(..., help="backup id or folder"),
    dest: Path | None = _DEST,
    config: Path | None = _CONFIG,
) -> None:
    """Re-check a backup's checksums, schema versions and row counts."""
    settings = _settings(config)
    try:
        path = _resolve(_target(settings, dest), backup)
    except BackupError as exc:
        _audit(settings, "backup.verify", backup, "failed", error=str(exc))
        _fail(str(exc))
    report = verify_backup(path)
    if report.findings:
        _audit(settings, "backup.verify", path.name, "failed", problems=report.findings[:20])
        _fail("\n".join([f"backup {path} FAILED verification:", *report.findings]))
    _audit(settings, "backup.verify", path.name, "succeeded")
    typer.echo(f"backup {path} OK")


@app.command()
def restore(
    backup: str = typer.Argument(..., help="backup id or folder"),
    data_dir: Path | None = _DATA_DIR,
    force: bool = _FORCE,
    reason: str | None = _REASON,
    dest: Path | None = _DEST,
    config: Path | None = _CONFIG,
    keep_purged_chats: bool = _KEEP_PURGED_CHATS,
) -> None:
    """Restore a backup into an empty data dir, then run migrations."""
    settings = _settings(config)
    why = _restore_reason(reason)
    try:
        path = _resolve(_target(settings, dest), backup)
    except BackupError as exc:
        _audit(settings, "backup.restore", backup, "failed", error=str(exc), reason=why)
        _fail(str(exc))
    target = DataPaths.under(data_dir) if data_dir else DataPaths.from_settings(settings)
    where = str(target.lake.parent)
    try:
        result = restore_backup(
            path,
            target,
            force=force,
            deletions_from=Path(settings.state.path),
            settings=settings,
            keep_purged_chats=keep_purged_chats,
        )
    except RestoreError as exc:
        _audit(
            settings,
            "backup.restore",
            path.name,
            "failed",
            data_dir=where,
            error=str(exc),
            reason=why,
        )
        _fail(f"restore refused: {exc}")
    _audit(
        settings,
        "backup.restore",
        path.name,
        "succeeded",
        data_dir=where,
        force=force,
        reason=why,
    )
    typer.echo(f"restored {path} into {target.lake.parent}")
    for aside in result.moved_aside:
        typer.echo(f"previous data kept at {aside}")
    for warning in result.warnings:
        typer.echo(f"warning: {warning}", err=True)
    secured = result.secured
    typer.echo(f"sessions ended: {secured.sessions_ended} (everyone signs in again)")
    if secured.deletions_replayed:
        typer.echo(f"account deletions replayed: {len(secured.deletions_replayed)}")
    if secured.purged_chats_back:
        done = "kept" if secured.purged_chats_kept else "purged again"
        typer.echo(f"assistant chats purged after the backup: {secured.purged_chats_back} ({done})")
    typer.echo(
        f"API tokens still working: {secured.tokens_working}"
        f" ({secured.tokens_revoked} revoked again, {secured.people_told} people told)"
    )
    for halt in secured.halted:
        typer.echo(
            f"halted {halt.portfolio_id} (halt #{halt.halt_id}): run a reconcile, then an admin"
            " clears it with a reason"
        )
    if secured.health_halt_id is not None:
        typer.echo(
            f"new buys held (halt #{secured.health_halt_id}) until a health check passes:"
            " run stonks health"
        )
    if result.lake_migrations_applied or result.state_migrations_applied:
        typer.echo(
            f"migrations applied: lake {result.lake_migrations_applied}, "
            f"state {result.state_migrations_applied}"
        )


@app.command("undo-restore")
def undo_restore_cmd(
    data_dir: Path | None = _UNDO_DIR,
    reason: str | None = _REASON,
    config: Path | None = _CONFIG,
) -> None:
    """Put back the data from before a restore that was cut off.

    Removes what the unfinished restore had copied in and moves the old
    files back to their names. Stonks starts again after it."""
    from stonks.ops.restore import undo_restore

    settings = _settings(config)
    target = DataPaths.under(data_dir) if data_dir else DataPaths.from_settings(settings)
    try:
        undone = undo_restore(target, settings=settings)
    except RestoreError as exc:
        _fail(f"nothing more was put back: {exc}")
    _audit(
        settings,
        "backup.restore",
        undone.backup_id,
        "failed",
        data_dir=str(target.state.parent),
        error="the restore was cut off, and the data from before it was put back",
        reason=(reason or "").strip() or "none given",
    )
    typer.echo(f"undid the unfinished restore of {undone.backup_id}")
    for original, _ in undone.moved:
        typer.echo(f"back in place: {original}")


@app.command("list")
def list_backups(
    dest: Path | None = _DEST, config: Path | None = _CONFIG, as_json: bool = JSON_FLAG
) -> None:
    """List backups, newest first."""
    settings = _settings(config)
    target = _target(settings, dest)
    refs = target.list()
    held = held_for_upgrades(settings)
    if as_json:
        print_json(
            [
                {"id": r.id, "created_at": r.created_at, "kept_for_upgrade": r.id in held}
                for r in refs
            ]
        )
        return
    if not refs:
        typer.echo(f"no backups under {target.root}")
    for ref in refs:
        note = "  kept: from before an upgrade still on trial" if ref.id in held else ""
        typer.echo(f"{ref.id}  {ref.created_at.isoformat()}{note}")


@app.command()
def prune(dest: Path | None = _DEST, config: Path | None = _CONFIG) -> None:
    """Delete backups the retention policy no longer keeps."""
    settings = _settings(config)
    target = _target(settings, dest)
    held = held_for_upgrades(settings)
    for old in expired_backups(target.list(), settings.backup.retention, held=held):
        try:
            target.delete(old.id)
        except Exception as exc:
            _audit(settings, "backup.prune", old.id, "failed", error=str(exc), reason=PRUNE_REASON)
            raise
        _audit(settings, "backup.prune", old.id, "succeeded", reason=PRUNE_REASON)
        typer.echo(f"pruned {old.id}")


_SNAPSHOT_ROOT = typer.Argument(..., help="folder a restic snapshot was restored into")
_TARGET_DIR = typer.Option(..., "--data-dir", help="the data folder to restore into")
_RESTORED_DIR = typer.Argument(..., help="the restored data folder")
_SNAPSHOT_OPT = typer.Option(
    ..., "--snapshot", help="the restic restore folder it came from (for row counts)"
)


def _counts_text(counts: dict[str, int]) -> str:
    return " ".join(f"{table}={n}" for table, n in counts.items())


@app.command("restore-snapshot")
def restore_snapshot_cmd(
    root: Path = _SNAPSHOT_ROOT,
    data_dir: Path = _TARGET_DIR,
    config: Path | None = _CONFIG,
) -> None:
    """Restore state, artifacts and lake from a restored restic snapshot.

    Existing data in the data folder is moved aside, never deleted. Used by
    deploy/backup/restore.sh.
    """
    from stonks.ops.disaster import DisasterRestoreError, restore_snapshot

    try:
        result = restore_snapshot(root, data_dir, settings=_settings(config))
    except DisasterRestoreError as exc:
        _fail(f"restore refused: {exc}")
    typer.echo(f"restored {result.snapshot.kind} {result.snapshot.path} into {data_dir}")
    typer.echo(f"rows checked: {_counts_text(result.expected)}")
    for aside in result.moved_aside:
        typer.echo(f"previous data kept at {aside}")
    for warning in result.warnings:
        typer.echo(f"warning: {warning}", err=True)
    secured = result.secured
    typer.echo(f"sessions ended: {secured.sessions_ended} (everyone signs in again)")
    if secured.deletions_replayed:
        typer.echo(f"account deletions replayed: {len(secured.deletions_replayed)}")
    if secured.purged_chats_back:
        done = "kept" if secured.purged_chats_kept else "purged again"
        typer.echo(f"assistant chats purged after the backup: {secured.purged_chats_back} ({done})")
    typer.echo(
        f"API tokens still working: {secured.tokens_working}"
        f" ({secured.tokens_revoked} revoked again, {secured.people_told} people told)"
    )
    for halt in secured.halted:
        typer.echo(
            f"halted {halt.portfolio_id} (halt #{halt.halt_id}): run a reconcile, then an admin"
            " clears it with a reason"
        )
    if secured.health_halt_id is not None:
        typer.echo(
            f"new buys held (halt #{secured.health_halt_id}) until a health check passes:"
            " run stonks health"
        )


@app.command("check-restore")
def check_restore_cmd(
    data_dir: Path = _RESTORED_DIR,
    snapshot: Path = _SNAPSHOT_OPT,
) -> None:
    """Fail unless the restored state DB holds the snapshot's users,
    strategies and orders, and the lake and artifacts are there."""
    from stonks.ops.disaster import (
        DisasterRestoreError,
        check_restored,
        expected_counts,
        find_snapshot,
    )

    try:
        expected = expected_counts(find_snapshot(snapshot))
    except DisasterRestoreError as exc:
        _fail(f"restore check FAILED: {exc}")
    problems = check_restored(data_dir, expected)
    if problems:
        _fail("\n".join(["restore check FAILED:", *problems]))
    typer.echo(f"restore check passed: {_counts_text(expected)}")


# ---- off the machine (REQ-OPS-BAK-13, REQ-OPS-BAK-17) ----------------------------------

offsite_app = typer.Typer(
    help="Encrypted backups off the machine (\\[backup.offsite]): push, list, fetch, drill.",
    no_args_is_help=True,
)
app.add_typer(offsite_app, name="offsite")

_BACKUP_ID = typer.Option(None, "--id", help="a backup id (default: the newest)")
_FETCH_TO = typer.Option(..., "--to", help="folder to unpack the backup into")
_WORKDIR = typer.Option(None, "--workdir", help="scratch folder (default: temp)")
_KEEP = typer.Option(False, "--keep", help="keep the restored data to look at")


@offsite_app.command("keygen")
def offsite_keygen() -> None:
    """Print a new backup key for STONKS_BACKUP_KEYS. Keep a copy in your
    password manager: without it the copies in the bucket cannot be opened."""
    from stonks.security.crypto import generate_key

    typer.echo(f"STONKS_BACKUP_KEYS=b1:{generate_key()}")


@offsite_app.command("setup")
def offsite_setup(config: Path | None = _CONFIG) -> None:
    """Once per disk, share or server: make the folder for the copies and
    mark it. A push refuses an unmarked folder, so an unplugged disk never
    turns into a copy on this one. For a bucket it only checks access."""
    from stonks.ops.offsite.service import OffsiteError, offsite_target
    from stonks.ops.offsite.store import ObjectStoreError

    try:
        target = offsite_target(_settings(config), need_key=False)
        target.store.setup()
        held = len(target.list())
    except (OffsiteError, ObjectStoreError, BackupError) as exc:
        _fail(f"setup failed: {exc}")
    typer.echo(f"{target.store.describe()} is ready ({held} backups in it)")


@offsite_app.command("push")
def offsite_push(backup_id: str | None = _BACKUP_ID, config: Path | None = _CONFIG) -> None:
    """Send the newest local backup, encrypted, to the bucket, then prune
    the bucket. Reads only the backups folder, so it works while the app runs."""
    from stonks.ops.offsite.service import OffsiteError, push_offsite

    settings = _settings(config)
    try:
        result = push_offsite(settings, backup_id=backup_id)
    except OffsiteError as exc:
        _fail(f"off-machine backup failed: {exc}")
    verb = "sent" if result.uploaded else "already in"
    typer.echo(f"backup {result.backup_id} {verb} {result.where}")
    for old in result.pruned:
        typer.echo(f"pruned {old} from the bucket")


@offsite_app.command("list")
def offsite_list(config: Path | None = _CONFIG, as_json: bool = JSON_FLAG) -> None:
    """List the backups in the bucket, newest first."""
    from stonks.ops.offsite.service import OffsiteError, offsite_target

    try:
        refs = offsite_target(_settings(config), need_key=False).list()
    except (OffsiteError, BackupError) as exc:
        _fail(str(exc))
    if as_json:
        print_json([{"id": r.id, "created_at": r.created_at} for r in refs])
        return
    if not refs:
        typer.echo("no backups in the bucket")
    for ref in refs:
        typer.echo(f"{ref.id}  {ref.created_at.isoformat()}")


@offsite_app.command("status")
def offsite_status(config: Path | None = _CONFIG, as_json: bool = JSON_FLAG) -> None:
    """The newest copy off the machine, its age against the RPO, and the
    last restore drills against the RTO. Exit code 1 when health would fail."""
    from stonks.ops.offsite.service import offsite_health, read_drills, read_status

    settings = _settings(config)
    health = offsite_health(settings)
    status = read_status(settings)
    if as_json:
        print_json(
            {
                "ok": health.ok,
                "detail": health.detail,
                "last_push_at": status.last_push_at,
                "drills": read_drills(settings, limit=3),
            }
        )
        if not health.ok:
            raise typer.Exit(code=1)
        return
    typer.echo(f"{'ok' if health.ok else 'FAIL'}: {health.detail}")
    if status.last_push_at:
        typer.echo(f"last push: {status.last_push_at}")
    for drill in read_drills(settings, limit=3):
        verdict = "passed" if drill.get("ok") else "FAILED"
        minutes = float(drill.get("duration_seconds", 0)) / 60
        typer.echo(
            f"drill {drill.get('started_at')}: {verdict}, {minutes:.1f} min "
            f"(RTO {drill.get('rto_hours')}h), backup {drill.get('backup_age_hours')}h old "
            f"(RPO {drill.get('rpo_hours')}h)"
        )
    if not health.ok:
        raise typer.Exit(1)


@offsite_app.command("fetch")
def offsite_fetch(
    backup_id: str | None = _BACKUP_ID,
    to: Path = _FETCH_TO,
    config: Path | None = _CONFIG,
) -> None:
    """Download and decrypt a backup from the bucket. Then restore it with
    `stonks backup restore <folder> --data-dir ...`."""
    from stonks.ops.offsite.service import OffsiteError, offsite_target

    settings = _settings(config)
    try:
        target = offsite_target(settings)
        if backup_id is None:
            refs = target.list()
            if not refs:
                _fail("no backups in the bucket")
            backup_id = refs[0].id
        folder = target.fetch(backup_id, to)
    except (OffsiteError, BackupError) as exc:
        _fail(f"fetch failed: {exc}")
    report = verify_backup(folder)
    if not report.ok:
        _fail("\n".join([f"backup {folder} FAILED verification:", *report.problems]))
    typer.echo(f"backup {backup_id} fetched and verified at {folder}")
    typer.echo(f"next: stonks backup restore {folder} --data-dir <new data folder>")


_LOCAL = typer.Option(
    False, "--local", help="drill from the newest local backup instead of the bucket"
)


@offsite_app.command("drill")
def offsite_drill(
    backup_id: str | None = _BACKUP_ID,
    workdir: Path | None = _WORKDIR,
    keep: bool = _KEEP,
    local: bool = _LOCAL,
    config: Path | None = _CONFIG,
) -> None:
    """Restore drill: fetch a copy from the bucket (or with --local the
    newest local backup), verify it, restore it into a scratch folder and
    check it, timed against the RTO. Never touches the data in use.
    The result goes to <backups>/offsite/drills.jsonl."""
    from stonks.ops.offsite.service import run_local_restore_drill, run_restore_drill

    drill = run_local_restore_drill if local else run_restore_drill
    result = drill(_settings(config), backup_id=backup_id, workdir=workdir, keep=keep)
    minutes = result.duration_seconds / 60
    steps = ", ".join(f"{k} {v:.0f}s" for k, v in result.steps.items())
    typer.echo(
        f"drill of {result.backup_id}: {minutes:.1f} min ({steps}); "
        f"RTO {result.rto_hours:g}h; backup {result.backup_age_hours:g}h old, "
        f"RPO {result.rpo_hours:g}h"
    )
    if result.data_dir:
        typer.echo(f"restored data kept at {result.data_dir}")
    if not result.ok:
        _fail("\n".join(["restore drill FAILED:", *result.problems]))
    typer.echo("restore drill passed")
