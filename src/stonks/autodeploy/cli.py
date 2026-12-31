"""``stonks-deploy run | status | pause | resume | deploy-now | restart |
rollback [--restore ID] | cutover | self-check`` (docs/deploy.md, Local PC without
Docker).

Commands for a running deployer go through its inbox, so they run in
order with the deploys. ``restart`` and ``rollback --restore`` also work
while no deployer runs: they take the deploy lock themselves. Nothing here
prints a secret.
"""

from __future__ import annotations

import argparse
import contextlib
import getpass
import importlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from stonks.autodeploy.contract import (
    RESTORE_PHRASE,
    STATE_FILE,
    DeployState,
)
from stonks.autodeploy.files import read_model
from stonks.autodeploy.settings import SettingsError, default_home, load_settings, read_env_file

_MODULES = (
    "contract",
    "settings",
    "files",
    "system",
    "http",
    "github",
    "planner",
    "guards",
    "release",
    "rehearsal",
    "app_client",
    "runner",
    "swap",
    "gate",
    "rollback",
    "retry",
    "holds",
    "audit",
    "journal",
    "history",
    "control",
    "notices",
    "selfupdate",
    "pipeline",
    "agent",
)


#: ``run`` found another deployer running; supervisor.ps1 knows this code.
INSTANCE_BUSY_EXIT_CODE = 4


def _now() -> datetime:
    return datetime.now(UTC)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="stonks-deploy", description="The Stonks pull deployer.")
    parser.add_argument(
        "--home",
        type=Path,
        default=None,
        help="deploy home (default %%LOCALAPPDATA%%\\StonksDeploy)",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run", help="run the deployer loop (the supervisor starts this)")
    status = sub.add_parser("status", help="phase, running release, last deploys")
    status.add_argument("--json", action="store_true")
    for name, text in (
        ("pause", "pause automatic deploys"),
        ("resume", "resume automatic deploys"),
    ):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--reason", default="")
    now = sub.add_parser("deploy-now", help="deploy the newest green commit now (still drains)")
    now.add_argument("--reason", required=True)
    now.add_argument("--sha", default=None)
    now.add_argument(
        "--checkpoint-jobs", action="store_true", help="let lab-type jobs park and resume"
    )
    restart = sub.add_parser("restart", help="drain, restart the same release, resume")
    restart.add_argument("--reason", required=True)
    restart.add_argument("--wait", type=int, default=1800, help="seconds to wait for the outcome")
    rollback = sub.add_parser("rollback", help="back to the previous release")
    rollback.add_argument("--reason", required=True)
    rollback.add_argument(
        "--restore",
        metavar="BACKUP_ID",
        default=None,
        help="restore this backup first (failed-down)",
    )
    rollback.add_argument(
        "--confirm", default=None, help=f"type {RESTORE_PHRASE} (asked when missing)"
    )
    rollback.add_argument("--wait", type=int, default=1800)
    cutover = sub.add_parser(
        "cutover", help="once: install the first release while the app is stopped"
    )
    cutover.add_argument("--reason", required=True)
    cutover.add_argument("--sha", default=None, help="default: the head of main")
    sub.add_parser("self-check", help="check this copy of the deployer can run")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    home: Path = args.home or default_home()
    if args.command == "self-check":
        return self_check(home)
    try:
        settings = load_settings(home)
    except SettingsError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    from stonks.autodeploy.agent import Agent, build_parts

    if args.command == "run":
        from stonks.autodeploy.control import InstanceBusy

        try:
            return Agent(build_parts(home, settings)).run_forever()
        except InstanceBusy as exc:
            # Not a crash: the supervisor waits and looks again (finding 11).
            print(str(exc), file=sys.stderr)
            return INSTANCE_BUSY_EXIT_CODE
    if args.command == "status":
        return _status(home, as_json=args.json)
    parts = build_parts(home, settings)
    actor = getpass.getuser()
    from stonks.autodeploy.control import InstanceLock, new_command

    deployer_running = InstanceLock(home, parts.machine.probe).running_pid() is not None
    if args.command in ("pause", "resume"):
        command = new_command(args.command, actor, args.reason, _now())
        if deployer_running:
            parts.inbox.submit(command)
            print(f"{args.command} sent to the deployer")
        else:
            Agent(parts).handle(command)
            print(_outcome_text(parts, command.id))
        return 0
    if args.command == "deploy-now":
        if not deployer_running:
            print("the deployer is not running; start the 'Stonks deployer' task", file=sys.stderr)
            return 1
        command = new_command(
            "deploy_now", actor, args.reason, _now(), sha=args.sha, force_jobs=args.checkpoint_jobs
        )
        parts.inbox.submit(command)
        return _wait_outcome(parts, command.id, 120)
    if args.command == "cutover":
        return _cutover(parts, args, actor)
    if args.command == "rollback" and args.restore:
        return _restore(parts, args, actor)
    action = "restart" if args.command == "restart" else "rollback"
    command = new_command(action, actor, args.reason, _now())
    if deployer_running:
        parts.inbox.submit(command)
        return _wait_outcome(parts, command.id, args.wait)
    Agent(parts).handle(command)
    print(_outcome_text(parts, command.id))
    done = parts.inbox.outcome(command.id)
    return 0 if done is not None and done.outcome == "done" else 1


def _cutover(parts, args, actor: str) -> int:
    from stonks.autodeploy.pipeline import Deferred

    if _deployer_running(parts):
        print("stop the 'Stonks deployer' task first; the cutover runs alone", file=sys.stderr)
        return 1
    parts.mirror.fetch()
    sha = args.sha or parts.remote.head()
    outcome = parts.pipeline.cutover(sha, actor, args.reason)
    if isinstance(outcome, Deferred):
        print(f"not done: {outcome.reason}", file=sys.stderr)
        return 1
    record = outcome.record
    print(f"{record.result}: {record.sha[:7]} {record.reason or ''}".strip())
    return 0 if record.result == "deployed" else 1


def _deployer_running(parts) -> bool:
    from stonks.autodeploy.control import InstanceLock

    return InstanceLock(parts.home, parts.machine.probe).running_pid() is not None


def _outcome_text(parts, command_id: str) -> str:
    done = parts.inbox.outcome(command_id)
    if done is None:
        return "no outcome recorded"
    return f"{done.action}: {done.outcome} {done.detail}".strip()


def _wait_outcome(parts, command_id: str, seconds: int) -> int:
    waited = 0
    while waited < seconds:
        done = parts.inbox.outcome(command_id)
        if done is not None:
            print(_outcome_text(parts, command_id))
            return 0 if done.outcome == "done" else 1
        parts.machine.clock.sleep(2)
        waited += 2
    print("the deployer has not finished the command yet; see stonks-deploy status")
    return 1


def _restore(parts, args, actor: str) -> int:
    from stonks.autodeploy.audit import AuditOutbox
    from stonks.autodeploy.contract import DeployAuditRecord, HistoryRecord
    from stonks.autodeploy.control import LockBusy
    from stonks.autodeploy.rollback import restore_and_roll_back

    phrase = args.confirm
    if phrase is None and sys.stdin.isatty():
        phrase = input(f"Type {RESTORE_PHRASE} to restore backup {args.restore} and roll back: ")
    previous = parts.swapper.pointers.previous()
    before = parts.swapper.pointers.current()
    if previous is None:
        print("there is no previous release to roll back to", file=sys.stderr)
        return 1
    started = _now()
    deploy_id = f"rst-{started:%Y%m%d-%H%M%S}-{previous.sha[:7]}"
    try:
        # Killed half way, its restore may still copy files.
        parts.lock.acquire(deploy_id, started, keep_if_dead=True)
    except LockBusy as exc:
        print(str(exc), file=sys.stderr)
        return 1
    try:
        env = read_env_file(parts.settings.env_file)
        env = {**os.environ, **env, "STONKS_DATA_DIR": str(parts.settings.data_dir)}
        gate = parts.pipeline.gate
        result = restore_and_roll_back(
            shell=parts.machine.shell,
            swapper=parts.swapper,
            gate=gate,
            previous=previous,
            backup_id=args.restore,
            phrase=phrase or "",
            data_dir=parts.settings.data_dir,
            env=env,
            deploy_id=deploy_id,
        )
        if result.ok:
            parts.swapper.pointers.set_current(previous.model_copy(update={"await_release": None}))
            with contextlib.suppress(Exception):
                parts.app.drain_release(deploy_id)
            parts.pipeline.retries.clear()
        ended = _now()
        parts.history.append(
            HistoryRecord(
                id=deploy_id,
                sha=previous.sha,
                pr=previous.pr,
                title=previous.title,
                trigger="manual",
                actor=actor,
                started_at=started,
                ended_at=ended,
                duration_s=(ended - started).total_seconds(),
                result="rolled_back" if result.ok else "failed_down",
                reason=(
                    f"restored backup {args.restore}: {args.reason}" if result.ok else result.reason
                ),
                backup_id=args.restore,
                from_sha=before.sha if before else None,
                kind="rollback",
            )
        )
        # The app was down, so its audit row follows once it is up (CD-23).
        outbox = AuditOutbox(parts.home, parts.app)
        outbox.add(
            DeployAuditRecord(
                id=deploy_id,
                action="restore_rollback",
                actor=actor,
                outcome="succeeded" if result.ok else "failed",
                reason=args.reason,
                error=None if result.ok else (result.reason or "no reason given")[:2000],
                backup_id=args.restore,
                sha=previous.sha,
                from_sha=before.sha if before else None,
                at=ended,
            )
        )
        outbox.flush()
    finally:
        parts.lock.release()
    print("restored and rolled back" if result.ok else f"not done: {result.reason}")
    return 0 if result.ok else 1


def _status(home: Path, *, as_json: bool) -> int:
    from stonks.autodeploy.history import History

    state = read_model(home / STATE_FILE, DeployState)
    recent = History(home).recent(5)
    if as_json:
        print(
            json.dumps(
                {
                    "state": state.model_dump(mode="json") if state else None,
                    "recent": [r.model_dump(mode="json") for r in recent],
                },
                indent=2,
            )
        )
        return 0
    if state is None:
        print("no state yet: the deployer has not run")
    else:
        running = state.running.sha[:7] if state.running else "none"
        print(
            f"phase {state.phase}, running {running}, updated {state.updated_at:%Y-%m-%d %H:%M:%S} UTC"
        )
        if state.paused:
            print(f"paused by {state.paused.by}: {state.paused.reason}")
        for blocker in state.blockers:
            print(f"waiting: {blocker.label}")
        if state.installer_update_waiting:
            print("installer update waiting: run deploy/pc/install.ps1 once")
        for line in _deployer_lines(state):
            print(line)
    for record in recent:
        print(
            f"{record.ended_at:%Y-%m-%d %H:%M} {record.result:<17} {record.sha[:7]} {record.reason or ''}"
        )
    return 0


_UPDATE_WORDS = {
    "updated": "self-update done",
    "not_needed": "self-update not needed",
    "skipped": "self-update skipped",
    "failed": "self-update failed",
}


def _deployer_lines(state: DeployState) -> list[str]:
    """Which deployer build runs and its last self-update (REQ-OPS-CD-63)."""
    info = state.deployer
    build = info.sha[:7] if info.sha else "unknown"
    started = f", started {info.started_at:%Y-%m-%d %H:%M} UTC" if info.started_at else ""
    updated = (
        f", last updated itself {info.last_updated_at:%Y-%m-%d %H:%M} UTC"
        if info.last_updated_at
        else ", never updated itself"
    )
    lines = [f"deployer {build}{started}{updated}"]
    if info.pointer_sha:
        lines.append(f"deployer.json names {info.pointer_sha[:7]}: it starts when this one exits")
    last = info.last_update
    if last is not None:
        words = _UPDATE_WORDS.get(last.result, last.result)
        reason = f": {last.reason}" if last.reason else ""
        lines.append(f"{words} for {last.to_sha[:7]} at {last.at:%Y-%m-%d %H:%M} UTC{reason}")
    if info.warning:
        lines.append(f"warning: {info.warning}")
    return lines


def self_check(home: Path) -> int:
    """This copy imports, reads its settings and can write its home."""
    problems: list[str] = []
    for name in _MODULES:
        try:
            importlib.import_module(f"stonks.autodeploy.{name}")
        except Exception as exc:
            problems.append(f"import {name}: {exc}")
    try:
        settings = load_settings(home)
        if not settings.env_file.is_file():
            problems.append(f"the env file {settings.env_file} is missing")
        else:
            # The launcher reads bin/app-env.json; a fresh install has none yet.
            from stonks.autodeploy.pipeline import write_app_env

            write_app_env(home, settings)
    except SettingsError as exc:
        problems.append(str(exc))
    except OSError as exc:
        problems.append(f"the deploy home is not writable: {exc}")
    probe = home / ".self-check"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        problems.append(f"the deploy home is not writable: {exc}")
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print("self-check ok")
    return 1 if problems else 0
