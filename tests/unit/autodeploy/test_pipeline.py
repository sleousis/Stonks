"""One deploy end to end over fakes (docs/design/auto-deploy.md section 6)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from stonks.autodeploy.contract import HOLD_FILE, STOP_FILE, Blocker, Migrations
from stonks.autodeploy.pipeline import Deferred, DeployRequest, Done

from .fakes import ReleaseBehaviour
from .harness import NEW, OLD, make_harness

#: A release that migrates the lake: the deploy takes the app's full backup.
LAKE_MIGRATION = Migrations(state=["001_init"], lake=["001_init", "002_more"])
#: A release that migrates only the state DB: a state snapshot is enough.
STATE_MIGRATION = Migrations(state=["001_init", "078_drain"], lake=["001_init"])


def _done(outcome) -> Done:
    assert isinstance(outcome, Done), outcome
    return outcome


def test_happy_deploy_drains_backs_up_swaps_gates_and_resumes(tmp_path: Path) -> None:
    """REQ-OPS-CD-10, CD-15, CD-18, CD-19, CD-20, CD-58, CD-62."""
    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = LAKE_MIGRATION
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "deployed"
    assert done.record.backup_id == "b-20261206-1200"
    assert done.record.from_sha == OLD
    assert done.record.downtime_s is not None and done.record.downtime_s < 90
    # The order the design asks for: banner, drain, backup inside the drain, exit, start, release.
    events = h.app.events
    assert events.index("banner 60") < events.index("drain deploy long_jobs=wait")
    assert events.index("backup drain=d1") < events.index("exit requested")
    assert (
        events.index("exit requested") < events.index(f"start {NEW[:7]}") < events.index("release")
    )
    current = h.current()
    assert current is not None and current.sha == NEW and current.await_release is None
    prev = h.swapper.pointers.previous()
    assert prev is not None and prev.sha == OLD
    assert not (h.home / HOLD_FILE).exists()
    kinds = [n.kind for n in h.app.notices]
    assert kinds == ["started", "done"]
    assert "backfill (unit DU:2026-11-30)" in h.app.notices[-1].text
    assert "Resumed: all" in h.app.notices[-1].text
    # Nothing was ever killed (CD-55).
    assert h.runner.force_stops == []
    assert h.journal.open_deploy() is None


def test_trading_blocker_defers_without_draining(tmp_path: Path) -> None:
    """REQ-OPS-CD-8, CD-50: a tick due soon defers; the app is not touched."""
    h = make_harness(tmp_path)
    h.app.blockers = [Blocker(kind="trading_due", label="tick 'Main' due at 15:30", hard=True)]
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW, trigger="manual"))
    assert isinstance(outcome, Deferred) and outcome.hard
    assert "tick 'Main'" in outcome.reason
    assert not any(e.startswith("drain") for e in h.app.events)
    assert h.current().sha == OLD
    assert not (h.home / HOLD_FILE).exists()


def test_lab_run_defers_auto_but_deploy_now_drains_and_waits(tmp_path: Path) -> None:
    """REQ-OPS-CD-11: Deploy now skips the soft blocker but still drains."""
    h = make_harness(tmp_path)
    h.app.blockers = [Blocker(kind="lab_run", label="lab run 'Momentum' is running")]
    auto = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(auto, Deferred)
    manual = _done(
        h.pipeline.deploy(DeployRequest(sha=NEW, trigger="manual", actor="ana", force_jobs=True))
    )
    assert manual.record.result == "deployed" and manual.record.actor == "ana"
    assert "drain deploy long_jobs=checkpoint" in h.app.events


def test_the_update_banner_shows_a_minute_before_the_swap(tmp_path: Path) -> None:
    """REQ-OPS-CD-30: a quick drain still leaves signed-in people about 60 s
    of warning before the app goes away."""
    h = make_harness(tmp_path, banner_seconds=60)
    _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert "banner 60" in h.app.events
    assert (h.app.exit_asked_at - h.app.banner_at).total_seconds() >= 60


def test_drain_past_deadline_defers_and_kills_nothing(tmp_path: Path) -> None:
    """REQ-OPS-CD-10, CD-56: the drain is lifted, nothing stopped, the old release serves."""
    h = make_harness(tmp_path)
    h.app.drain_mode = "busy"
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred) and outcome.drain_tried
    assert "lab run 'Momentum'" in outcome.reason
    assert h.app.up and h.current().sha == OLD
    assert "exit requested" not in h.app.events
    assert not (h.home / HOLD_FILE).exists()
    assert h.runner.force_stops == []


def test_refused_drain_defers(tmp_path: Path) -> None:
    """REQ-OPS-CD-50."""
    h = make_harness(tmp_path)
    h.app.drain_mode = "refuse"
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred) and "tick is due" in outcome.reason
    assert h.current().sha == OLD


def test_backup_failure_undrains_and_aborts(tmp_path: Path) -> None:
    """REQ-OPS-CD-18."""
    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = LAKE_MIGRATION
    h.app.backup_fails = True
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "aborted"
    assert "drain cancel" in h.app.events and "exit requested" not in h.app.events
    assert h.current().sha == OLD and h.app.up


def test_an_older_app_backup_is_verified_on_disk_with_the_current_release(
    tmp_path: Path,
) -> None:
    """REQ-OPS-CD-18: the running release's own CLI checks the backup, hidden
    and with a limit of hours, while the app stays drained (2026-12-15)."""
    from .fakes import FakeProc

    h = make_harness(tmp_path, backup_verify_timeout_seconds=4 * 3600)
    h.builder.migrations[NEW] = LAKE_MIGRATION
    h.builder.shell = h.shell  # type: ignore[attr-defined]
    h.app.verified_in_job = False
    h.shell.proc_factory = lambda: FakeProc(0)
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "deployed", done.record.reason
    [check] = [c for c in h.shell.spawned if c["args"][1:3] == ["backup", "verify"]]
    assert check["args"][3] == "b-20261206-1200"
    assert OLD in check["args"][0] and check["env"]["STONKS_DATA_DIR"] == str(tmp_path / "data")
    assert h.pipeline.worst_case_seconds() >= 4 * 3600


def test_a_backup_that_fails_on_disk_aborts_the_update(tmp_path: Path) -> None:
    from .fakes import FakeProc

    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = LAKE_MIGRATION
    h.builder.shell = h.shell  # type: ignore[attr-defined]
    h.app.verified_in_job = False
    h.shell.proc_factory = lambda: FakeProc(1)
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "aborted" and "verification" in (done.record.reason or "")
    assert "exit requested" not in h.app.events
    assert h.current().sha == OLD and h.app.up


def test_the_slow_part_of_the_backup_is_made_before_the_drain(tmp_path: Path) -> None:
    """REQ-OPS-CD-18: the app works on while the bar files are linked."""
    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = LAKE_MIGRATION
    _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    events = h.app.events
    assert events.index("prepare backup") < events.index("banner 60")
    assert events.index("prepare backup") < events.index("drain deploy long_jobs=wait")


def test_an_update_without_a_lake_migration_prepares_nothing(tmp_path: Path) -> None:
    h = make_harness(tmp_path)
    _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert "prepare backup" not in h.app.events


def test_a_failed_preparation_never_drains_the_app(tmp_path: Path) -> None:
    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = LAKE_MIGRATION
    h.app.prepare_fails = True
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "aborted" and "disk is full" in (done.record.reason or "")
    assert not any(e.startswith(("drain", "banner", "backup")) for e in h.app.events)
    assert h.current().sha == OLD and h.app.up


def test_trading_that_came_due_while_preparing_puts_the_drain_off(tmp_path: Path) -> None:
    """The preparation can take a while, so the app is asked again after it.
    The next try soon after does not prepare a second time."""
    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = LAKE_MIGRATION
    due = Blocker(kind="trading_due", label="tick 'Main' due at 15:30", hard=True)
    h.app.while_preparing = lambda: h.app.blockers.append(due)
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred) and "tick 'Main'" in outcome.reason
    assert h.app.events == ["prepare backup"]
    h.app.blockers = []
    h.clock.advance(600)
    _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert h.app.events.count("prepare backup") == 1
    assert h.current().sha == NEW


def test_failed_backups_wait_longer_each_time_and_a_good_one_ends_it(tmp_path: Path) -> None:
    from datetime import timedelta

    h = make_harness(tmp_path, backup_retry_minutes=60, backup_retry_max_minutes=180)
    h.builder.migrations[NEW] = LAKE_MIGRATION
    h.app.backup_fails = True
    waits = []
    for _ in range(4):
        _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
        retry = h.pipeline.backup_retries.get()
        assert retry is not None
        waits.append(retry.next_at - h.clock.now())
        h.clock.advance(60)
    assert waits == [timedelta(minutes=m) for m in (60, 120, 180, 180)]
    h.app.backup_fails = False
    assert _done(h.pipeline.deploy(DeployRequest(sha=NEW))).record.result == "deployed"
    assert h.pipeline.backup_retries.get() is None


def test_app_that_does_not_exit_is_left_to_exit_not_undrained_or_killed(tmp_path: Path) -> None:
    """REQ-OPS-CD-19, review finding 7: once the exit was asked for, the app
    is never undrained; it finishes its own shutdown on the old release."""
    h = make_harness(tmp_path)
    h.app.exits_on_request = False
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred) and "still running 60 s after" in outcome.reason
    assert h.app.events[-1] == "exit requested"
    assert "drain cancel" not in h.app.events
    assert h.runner.force_stops == []
    assert h.current().sha == OLD
    assert not (h.home / HOLD_FILE).exists()


def test_the_pointer_moves_only_after_the_process_has_exited(tmp_path: Path) -> None:
    """REQ-OPS-CD-19: a free port is not an exit. The app closes its stores
    after it stopped listening, and the state copy waits for that."""
    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = STATE_MIGRATION
    _state_db(tmp_path / "data" / "state.sqlite")
    h.app.exit_lag = 20
    phases: list[str] = []
    real = h.pipeline._take_snapshot

    def spy(run):
        status = h.app.launcher_status()
        phases.append(status.phase if status else "none")
        return real(run)

    h.pipeline._take_snapshot = spy  # type: ignore[method-assign]
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "deployed", done.record.reason
    assert phases == ["exited"]


def test_a_process_that_outlives_its_port_puts_the_deploy_off(tmp_path: Path) -> None:
    """REQ-OPS-CD-19: the port is free but the process hangs in its shutdown."""
    h = make_harness(tmp_path)
    h.app.exit_lag = 600
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred) and "still running 60 s after" in outcome.reason
    assert outcome.exit_failed
    assert h.current().sha == OLD
    assert h.runner.force_stops == [] and "drain cancel" not in h.app.events


def test_an_app_already_leaving_is_not_drained_again(tmp_path: Path) -> None:
    """The next try meets an app still in its shutdown: it is put off at
    once, without the ten minutes a drain may take."""
    h = make_harness(tmp_path)
    real = h.app.drain
    h.app.drain = lambda request: real(request).model_copy(  # type: ignore[method-assign]
        update={"state": "exiting"}
    )
    before = h.clock.now()
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred) and "still shutting down" in outcome.reason
    assert (h.clock.now() - before).total_seconds() < 60
    assert "drain cancel" not in h.app.events


def test_build_failure_leaves_the_running_app_alone(tmp_path: Path) -> None:
    """REQ-OPS-CD-15."""
    h = make_harness(tmp_path)
    h.builder.fail.add(NEW)
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "aborted" and "build failed" in (done.record.reason or "")
    assert h.app.events == [] and h.current().sha == OLD


def test_failed_rehearsal_aborts_before_any_downtime(tmp_path: Path) -> None:
    """REQ-OPS-CD-17."""
    h = make_harness(tmp_path)
    h.rehearsal.fail[NEW] = "the release did not answer /api/health within 60 s"
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "aborted"
    assert not any(e.startswith("drain") for e in h.app.events)


def test_low_memory_defers(tmp_path: Path) -> None:
    """REQ-OPS-CD-12."""
    h = make_harness(tmp_path)
    h.probe.memory_gb = 5.2
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred)
    assert outcome.blockers[0].label == "Waiting for free memory: 5.2 GB free, needs 8 GB."
    assert h.builder.builds == []


def test_busy_app_memory_does_not_block_a_deploy(tmp_path: Path) -> None:
    """REQ-OPS-CD-12: 6.2 GB free while the app holds 8.9 GB. The app's
    memory comes back at the swap, so the deploy goes ahead."""
    h = make_harness(tmp_path)
    h.probe.memory_gb, h.probe.app_gb = 6.2, 8.9
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "deployed"
    assert h.builder.builds == [NEW]
    assert set(h.probe.app_ports) == {h.settings.port}


def test_too_little_memory_for_the_build_defers_before_it(tmp_path: Path) -> None:
    h = make_harness(tmp_path)
    h.probe.memory_gb, h.probe.app_gb = 3.0, 12.0
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred)
    assert outcome.blockers[0].label.startswith("Waiting for free memory to build: 3.0 GB free")
    assert h.builder.builds == []


def test_missing_env_file_aborts_with_an_alert(tmp_path: Path) -> None:
    """REQ-OPS-CD-16."""
    h = make_harness(tmp_path)
    h.settings.env_file.unlink()
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "aborted" and "env file" in (done.record.reason or "")
    assert h.app.notices[-1].critical


def test_gate_failure_without_migration_rolls_back(tmp_path: Path) -> None:
    """REQ-OPS-CD-21."""
    h = make_harness(tmp_path)
    h.app.behaviours[NEW] = ReleaseBehaviour(mode="crash")
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "rolled_back"
    assert h.current().sha == OLD and h.app.up and h.app.sha == OLD
    assert OLD and f"start {OLD[:7]}" in h.app.events
    assert [n.kind for n in h.app.notices][-1] == "rolled_back"
    assert h.runner.force_stops == []


def test_gate_failure_after_a_migration_stays_down(tmp_path: Path) -> None:
    """REQ-OPS-CD-22: never an old release on a migrated store, never a restore by itself."""
    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = Migrations(
        state=["001_init", "068_drain"], lake=["001_init", "002_more"]
    )
    h.app.behaviours[NEW] = ReleaseBehaviour(mode="unhealthy")
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "failed_down" and done.record.migrations_applied
    assert (h.home / STOP_FILE).exists()
    assert h.current().sha == NEW
    assert f"start {OLD[:7]}" not in h.app.events
    # The app was stopped through its own drain; it stays down.
    h.clock.sleep(60)
    assert not h.app.up
    # The app is down, so the notice waits in the outbox for push (no
    # roster is cached here, so no direct Telegram went out).
    assert all(n.kind != "failed_down" for n in h.app.notices)
    outbox = list((h.home / "outbox").glob("*.json"))
    assert outbox, "the failed-down notice is queued for the app"
    text = outbox[0].read_text(encoding="utf-8")
    assert "b-20261206-1200" in text and "stonks-deploy rollback --restore" in text


def test_wrong_sha_fails_the_gate(tmp_path: Path) -> None:
    """REQ-OPS-CD-20."""
    h = make_harness(tmp_path)
    h.app.behaviours[NEW] = ReleaseBehaviour(sha_override="e" * 40)
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "rolled_back"
    assert "reports eeeeeee" in (done.record.reason or "")


def test_lock_held_by_another_deploy_defers(tmp_path: Path) -> None:
    """REQ-OPS-CD-32."""
    h = make_harness(tmp_path)
    h.probe.alive.add(4242)
    (h.home / "deploy.lock").write_text(
        '{"pid": 4242, "deploy_id": "dep-other", "started_at": "2026-12-06T11:59:00+00:00", "step": "gate"}',
        encoding="utf-8",
    )
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred) and "step gate" in outcome.reason


def test_restart_drains_and_starts_the_same_release(tmp_path: Path) -> None:
    """REQ-OPS-CD-55: a restart goes through the drain and resumes after."""
    h = make_harness(tmp_path)
    done = _done(h.pipeline.restart("ana", "settings change"))
    assert done.record.kind == "restart" and done.record.result == "deployed"
    assert h.current().sha == OLD
    assert "exit requested" in h.app.events and h.app.events[-1] == "release"
    assert h.runner.force_stops == []


def test_manual_rollback_refused_after_a_migration(tmp_path: Path) -> None:
    """REQ-OPS-CD-27."""
    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = Migrations(state=["001_init", "068_drain"], lake=["001_init"])
    _state_db(tmp_path / "data" / "state.sqlite")
    _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    refused = h.pipeline.manual_rollback("ana", "bad numbers")
    assert isinstance(refused, Deferred) and "restore on the PC" in refused.reason


def test_manual_rollback_without_migration(tmp_path: Path) -> None:
    """REQ-OPS-CD-26, CD-27."""
    h = make_harness(tmp_path)
    _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    done = _done(h.pipeline.manual_rollback("ana", "bad numbers"))
    assert done.record.result == "rolled_back" and done.record.kind == "rollback"
    assert h.current().sha == OLD


def test_journal_recovery_before_the_swap_lifts_the_drain(tmp_path: Path) -> None:
    """REQ-OPS-CD-34: a crash between the drain and the swap changes nothing."""
    h = make_harness(tmp_path)
    j = h.journal
    j.write(
        "dep-x",
        "plan",
        "start",
        h.clock.now(),
        sha=NEW,
        kind="deploy",
        old=h.current().model_dump(mode="json"),
    )
    j.write("dep-x", "drain", "start", h.clock.now())
    (h.home / HOLD_FILE).write_text("x", encoding="utf-8")
    done = h.pipeline.recover()
    assert done is not None and done.record.result == "aborted"
    assert "drain cancel" in h.app.events
    assert not (h.home / HOLD_FILE).exists()
    assert h.current().sha == OLD
    assert h.journal.open_deploy() is None


def test_journal_recovery_after_the_swap_finishes_the_gate(tmp_path: Path) -> None:
    """REQ-OPS-CD-34: the pointer names the new release, so its gate runs."""
    h = make_harness(tmp_path)
    old = h.current()
    info = h.builder.build(NEW)
    new = h.builder.pointer(info).model_copy(update={"await_release": "dep-y"})
    h.app.drain_exit()  # the old app exited before the crash
    h.swapper.pointers.switch(new, old)
    j = h.journal
    j.write(
        "dep-y",
        "plan",
        "start",
        h.clock.now(),
        sha=NEW,
        kind="deploy",
        old=old.model_dump(mode="json"),
    )
    j.write("dep-y", "swap", "start", h.clock.now())
    j.write(
        "dep-y",
        "swap",
        "end",
        h.clock.now(),
        release=new.model_dump(mode="json"),
        baseline=1,
        exit_at=h.clock.now().isoformat(),
    )
    (h.home / HOLD_FILE).write_text("x", encoding="utf-8")
    done = h.pipeline.recover()
    assert done is not None and done.record.result == "deployed"
    assert h.current().sha == NEW and h.app.released == ["dep-y"]


def test_self_update_hands_over_when_the_deployer_changed(tmp_path: Path) -> None:
    """REQ-OPS-CD-35."""
    h = make_harness(tmp_path)
    (h.home / "deployer.json").write_text(f'{{"sha": "{OLD}", "path": "x"}}', encoding="utf-8")
    h.mirror.paths[(OLD, NEW)] = ["src/stonks/autodeploy/agent.py"]
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.self_update
    assert any("self-check" in c for c in h.shell.commands()[-1])


def test_installer_change_is_flagged_not_applied(tmp_path: Path) -> None:
    """REQ-OPS-CD-35: a changed launcher waits for install.ps1."""
    h = make_harness(tmp_path)
    h.mirror.paths[(OLD, NEW)] = ["deploy/pc/run-app.ps1"]
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert not done.self_update
    assert any("installer update waiting" in n for n in done.notes)
    assert (h.home / "installer_waiting.json").exists()


def test_a_deploy_put_off_does_not_build_or_rehearse_again(tmp_path: Path) -> None:
    """REQ-OPS-CD-12, CD-13: a busy app costs no build; a put-off deploy rehearses once."""
    h = make_harness(tmp_path)
    h.app.blockers = [Blocker(kind="lab_run", label="lab run 'Momentum' is running")]
    for _ in range(3):
        assert isinstance(h.pipeline.deploy(DeployRequest(sha=NEW)), Deferred)
    assert h.builder.builds == [] and h.rehearsal.runs == []
    h.app.blockers = []
    h.app.drain_mode = "busy"
    for _ in range(2):
        assert isinstance(h.pipeline.deploy(DeployRequest(sha=NEW)), Deferred)
    assert h.rehearsal.runs == [NEW]
    h.app.drain_mode = "drained"
    assert _done(h.pipeline.deploy(DeployRequest(sha=NEW))).record.result == "deployed"
    assert h.rehearsal.runs == [NEW]


def test_gate_failure_after_a_migration_keeps_a_release_that_serves(tmp_path: Path) -> None:
    """Review finding 9: a migrated release that still serves stays up (an
    older one could not run on the stores anyway); held work resumes."""
    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = Migrations(state=["001_init", "068_drain"], lake=["001_init"])
    _state_db(tmp_path / "data" / "state.sqlite")
    h.app.behaviours[NEW] = ReleaseBehaviour(sha_override="e" * 40)
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "failed_down" and done.record.migrations_applied
    assert "keeps running" in (done.record.reason or "")
    assert not (h.home / STOP_FILE).exists()
    assert h.app.up and h.current().sha == NEW


def test_a_deploy_never_goes_back_to_an_older_commit(tmp_path: Path) -> None:
    """Review finding 6: deploy-now of an older commit is refused."""
    h = make_harness(tmp_path)
    h.mirror.order = [NEW, OLD]  # NEW is older than the running OLD
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "aborted" and "older than the running" in (
        done.record.reason or ""
    )
    assert not any(e.startswith("drain") for e in h.app.events)


def test_a_schema_downgrade_is_refused(tmp_path: Path) -> None:
    h = make_harness(tmp_path)
    old = h.current()
    h.pipeline.swapper.pointers.set_current(
        old.model_copy(update={"migrations": Migrations(state=["001_init", "069_x"])})
    )
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "aborted" and "schema downgrade" in (done.record.reason or "")


def _trading_due_in(h, minutes: float) -> None:
    from datetime import timedelta

    original = h.app.readiness
    due = h.clock.now() + timedelta(minutes=minutes)

    def readiness():
        return original().model_copy(update={"next_trading_fire_at": due})

    h.app.readiness = readiness  # type: ignore[method-assign]


def test_a_trading_run_due_within_a_whole_update_defers(tmp_path: Path) -> None:
    """Review finding 8: the next trading fire must be later than the
    longest an update can take."""
    h = make_harness(tmp_path)
    _trading_due_in(h, 20)
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred)
    assert outcome.blockers[0].kind == "trading_due"
    assert not any(e.startswith("drain") for e in h.app.events)


def test_an_update_without_a_lake_migration_needs_no_time_for_a_backup(tmp_path: Path) -> None:
    """The hours for the full backup and its check count only for a release
    that takes one."""
    h = make_harness(tmp_path)
    assert h.pipeline.worst_case_seconds("none") < 30 * 60
    assert h.pipeline.worst_case_seconds("state") < 30 * 60
    _trading_due_in(h, 60)
    assert _done(h.pipeline.deploy(DeployRequest(sha=NEW))).record.result == "deployed"


def test_an_update_with_a_lake_migration_still_needs_the_backups_hours(tmp_path: Path) -> None:
    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = LAKE_MIGRATION
    _trading_due_in(h, 60)
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred) and outcome.blockers[0].kind == "trading_due"
    assert not any(e.startswith(("drain", "prepare backup")) for e in h.app.events)
    assert h.current().sha == OLD


def test_an_update_put_off_for_its_backup_builds_only_once(tmp_path: Path) -> None:
    """The first try builds the release to learn that it migrates the lake.
    The next ones know it and stop before the build."""
    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = LAKE_MIGRATION
    _trading_due_in(h, 60)
    for _ in range(3):
        assert isinstance(h.pipeline.deploy(DeployRequest(sha=NEW)), Deferred)
    assert len(h.builder.builds) == 1


def test_a_down_app_the_owner_stopped_is_not_deployed_over(tmp_path: Path) -> None:
    """Review finding 4: exit code 0 means stopped on purpose."""
    from stonks.autodeploy.contract import LAUNCHER_FILE, LauncherStatus
    from stonks.autodeploy.files import write_json

    h = make_harness(tmp_path)
    h.app.up = False
    write_json(
        h.home / LAUNCHER_FILE,
        LauncherStatus(phase="exited", sha=OLD, start_count=1, last_exit_code=0, at=h.clock.now()),
    )
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred) and "stopped on purpose" in outcome.reason
    assert h.current().sha == OLD


def test_cutover_installs_the_first_release_while_the_app_is_stopped(tmp_path: Path) -> None:
    """Section 10: the dev checkout's app was stopped by hand; the cutover
    builds, rehearses, backs up offline, switches, starts and gates."""
    from stonks.autodeploy.contract import CURRENT_POINTER
    from stonks.autodeploy.system import RunResult

    h = make_harness(tmp_path)
    (h.home / CURRENT_POINTER).unlink()
    h.app.up = False
    h.builder.shell = h.shell  # type: ignore[attr-defined]
    h.shell.on(
        lambda a: a[1:3] == ["backup", "backup"],
        RunResult(0, "backup b-cut written to D:/backups/b-cut\n", ""),
    )
    h.shell.on(lambda a: a[1:3] == ["backup", "verify"], RunResult(0, "backup b-cut OK\n", ""))
    done = _done(h.pipeline.cutover(NEW, "owner", "first release"))
    assert done.record.result == "deployed", done.record.reason
    assert done.record.backup_id == "b-cut"
    assert h.current().sha == NEW
    assert h.pipeline.swapper.pointers.previous() is None  # no dev checkout to go back to
    backup_env = next(c["env"] for c in h.shell.calls if c["args"][1:3] == ["backup", "backup"])
    assert backup_env["STONKS_DATA_DIR"] == str(tmp_path / "data")


def _cutover_harness(tmp_path: Path, *, stored: str | None = '{"state": [1], "lake": [1]}'):
    """The dev checkout's app was stopped, its task saved and repointed."""
    from stonks.autodeploy.contract import CURRENT_POINTER
    from stonks.autodeploy.system import RunResult

    h = make_harness(tmp_path)
    (h.home / CURRENT_POINTER).unlink()
    h.app.up = False
    h.builder.shell = h.shell  # type: ignore[attr-defined]
    _state_db(tmp_path / "data" / "state.sqlite")
    h.shell.on(
        lambda a: len(a) > 2 and a[1] == "-c" and "schema_migrations" in a[2],
        RunResult(0, stored, "") if stored else RunResult(1, "", "locked"),
    )
    h.shell.on(
        lambda a: a[1:3] == ["backup", "backup"],
        RunResult(0, "backup b-cut written to D:/backups/b-cut\n", ""),
    )

    def serve_checkout() -> None:
        h.app.up = True
        h.app.sha = "devcheckout"
        h.app.events.append("start checkout")

    h.runner.original = serve_checkout
    return h


def test_a_first_release_that_fails_its_gate_hands_back_to_the_dev_checkout(
    tmp_path: Path,
) -> None:
    """REQ-OPS-CD-36: until the first release passes, the dev checkout is
    the way back. Its own task is restored and it serves again."""
    h = _cutover_harness(tmp_path)
    h.app.behaviours[NEW] = ReleaseBehaviour(mode="crash")
    done = _done(h.pipeline.cutover(NEW, "owner", "first release"))
    assert done.record.result == "rolled_back", done.record.reason
    assert "dev checkout" in (done.record.reason or "")
    assert h.app.up and h.app.sha == "devcheckout" and h.runner.restored == 1
    assert h.current() is None, "no release runs, so the cutover can be tried again"
    assert h.swapper.pointers.previous() is None
    assert not (h.home / HOLD_FILE).exists() and not (h.home / STOP_FILE).exists()
    assert h.runner.force_stops == []
    assert h.app.notices[-1].kind == "rolled_back"
    h.app.up = False
    h.runner.original = None
    h.app.behaviours.clear()
    h.runner.restored = 0
    assert _done(h.pipeline.cutover(NEW, "owner", "again")).record.result == "deployed"


def test_a_failed_first_release_that_still_serves_leaves_through_its_drain(tmp_path: Path) -> None:
    """REQ-OPS-CD-36, CD-55: never two apps on one lake, and nothing killed."""
    h = _cutover_harness(tmp_path)
    h.app.behaviours[NEW] = ReleaseBehaviour(sha_override="e" * 40)
    done = _done(h.pipeline.cutover(NEW, "owner", "first release"))
    assert done.record.result == "rolled_back", done.record.reason
    events = h.app.events
    assert events.index("exit requested") < events.index("start checkout")


def test_a_first_release_that_changed_the_database_never_goes_back(tmp_path: Path) -> None:
    """REQ-OPS-CD-22: the dev checkout cannot run on a migrated store."""
    h = _cutover_harness(tmp_path)
    h.builder.migrations[NEW] = STATE_MIGRATION
    h.app.behaviours[NEW] = ReleaseBehaviour(mode="crash")
    done = _done(h.pipeline.cutover(NEW, "owner", "first release"))
    assert done.record.result == "failed_down" and done.record.migrations_applied
    assert h.runner.restored == 0 and (h.home / STOP_FILE).exists()


def test_unreadable_stores_count_as_changed(tmp_path: Path) -> None:
    h = _cutover_harness(tmp_path, stored=None)
    h.app.behaviours[NEW] = ReleaseBehaviour(mode="crash")
    done = _done(h.pipeline.cutover(NEW, "owner", "first release"))
    assert done.record.result == "failed_down" and h.runner.restored == 0


def test_a_failed_cutover_without_a_saved_task_says_so(tmp_path: Path) -> None:
    h = _cutover_harness(tmp_path)
    h.runner.original = None
    h.app.behaviours[NEW] = ReleaseBehaviour(mode="crash")
    done = _done(h.pipeline.cutover(NEW, "owner", "first release"))
    assert done.record.result == "failed_down"
    assert "no release to roll back to" in (done.record.reason or "")


def test_the_dev_checkout_is_no_way_back_once_the_first_release_passed(tmp_path: Path) -> None:
    h = _cutover_harness(tmp_path)
    done = _done(h.pipeline.cutover(NEW, "owner", "first release"))
    assert done.record.result == "deployed" and done.record.from_sha is None
    assert h.swapper.pointers.previous() is None
    refused = h.pipeline.manual_rollback("owner", "x")
    assert isinstance(refused, Deferred) and refused.reason == "no previous release"


def test_a_cutover_cut_short_at_its_gate_still_hands_back(tmp_path: Path) -> None:
    """REQ-OPS-CD-34, CD-36: the journal remembers where it came from."""
    h = _cutover_harness(tmp_path)
    h.app.behaviours[NEW] = ReleaseBehaviour(mode="crash")

    def power_cut(*_a, **_k):
        raise KeyboardInterrupt

    real, h.pipeline._after_swap = h.pipeline._after_swap, power_cut  # type: ignore[method-assign]
    with pytest.raises(KeyboardInterrupt):
        h.pipeline.cutover(NEW, "owner", "first release")
    h.pipeline._after_swap = real  # type: ignore[method-assign]
    done = h.pipeline.recover()
    assert done is not None and done.record.result == "rolled_back", done
    assert h.runner.restored == 1 and h.app.sha == "devcheckout"


def test_cutover_refuses_while_the_app_runs(tmp_path: Path) -> None:
    h = make_harness(tmp_path)
    outcome = h.pipeline.cutover(NEW, "owner", "first release")
    assert isinstance(outcome, Deferred) and "still runs" in outcome.reason
    assert h.builder.builds == []


def _state_db(path: Path, rows: int = 3) -> None:
    import sqlite3

    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE IF NOT EXISTS t (n INTEGER)")
    con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    con.commit()
    con.close()


def test_a_release_without_migrations_takes_no_backup(tmp_path: Path) -> None:
    """REQ-OPS-CD-18: no store changes, so a rollback needs no restore and
    the app is not held drained behind an hours-long lake backup."""
    h = make_harness(tmp_path)
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "deployed"
    assert done.record.backup_id is None
    assert not any(e.startswith("backup") for e in h.app.events)
    assert not (h.home / "snapshots").exists()


def test_state_migrations_take_a_state_snapshot_once_the_app_exited(tmp_path: Path) -> None:
    """REQ-OPS-CD-18: only state migrations, so the deployer copies the
    state DB while the app is stopped, between its exit and the new start."""
    import sqlite3

    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = STATE_MIGRATION
    _state_db(tmp_path / "data" / "state.sqlite", rows=4)
    seen: list[bool] = []
    real = h.pipeline._take_snapshot

    def spy(run):
        seen.append(h.app.up)
        return real(run)

    h.pipeline._take_snapshot = spy  # type: ignore[method-assign]
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "deployed", done.record.reason
    assert seen == [False], "the snapshot is taken only while the app is stopped"
    assert done.record.backup_id == f"state-{done.record.id}"
    assert not any(e.startswith("backup") for e in h.app.events)
    copy = h.home / "snapshots" / done.record.backup_id / "state.sqlite"
    con = sqlite3.connect(copy)
    assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 4
    con.close()
    assert h.current().sha == NEW


def test_a_failed_snapshot_starts_the_running_release_again(tmp_path: Path) -> None:
    """Nothing is lost: the drained app exited cleanly, its pointer never
    moved, and the launcher starts it again with the work it parked."""
    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = STATE_MIGRATION  # and no state DB to copy
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "aborted"
    assert "snapshot" in (done.record.reason or "")
    assert h.current().sha == OLD
    assert not (h.home / HOLD_FILE).exists()
    h.clock.sleep(10)
    assert h.app.up and h.app.sha == OLD
    assert f"start {NEW[:7]}" not in h.app.events
    assert h.runner.force_stops == []


def test_cutover_takes_a_state_snapshot_when_the_lake_is_current(tmp_path: Path) -> None:
    """Section 10: the stopped stores are read (read only) with the
    release's own Python; with no new lake migration a state snapshot
    replaces the hours-long full backup."""
    import json as _json

    from stonks.autodeploy.contract import CURRENT_POINTER
    from stonks.autodeploy.system import RunResult

    h = make_harness(tmp_path)
    (h.home / CURRENT_POINTER).unlink()
    h.app.up = False
    h.builder.shell = h.shell  # type: ignore[attr-defined]
    h.builder.migrations[NEW] = STATE_MIGRATION
    _state_db(tmp_path / "data" / "state.sqlite")
    h.shell.on(
        lambda a: len(a) > 2 and a[1] == "-c" and "schema_migrations" in a[2],
        RunResult(0, _json.dumps({"state": [1], "lake": [1]}), ""),
    )
    done = _done(h.pipeline.cutover(NEW, "owner", "first release"))
    assert done.record.result == "deployed", done.record.reason
    assert (done.record.backup_id or "").startswith("state-")
    assert not any(c["args"][1:3] == ["backup", "backup"] for c in h.shell.calls)


def test_the_owner_restores_a_state_snapshot_and_rolls_back(tmp_path: Path) -> None:
    """REQ-OPS-CD-23: out of failed-down with the state snapshot the deploy
    took; the data it replaces is moved aside, the previous release runs."""
    import sqlite3

    from stonks.autodeploy.contract import RESTORE_PHRASE
    from stonks.autodeploy.rollback import restore_and_roll_back

    h = make_harness(tmp_path)
    state = tmp_path / "data" / "state.sqlite"
    _state_db(state, rows=2)
    h.builder.migrations[NEW] = STATE_MIGRATION
    h.app.behaviours[NEW] = ReleaseBehaviour(mode="unhealthy")
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "failed_down"
    snap = done.record.backup_id
    assert snap and snap.startswith("state-")
    _state_db(state, rows=5)  # what the failed release wrote
    h.clock.sleep(60)
    result = restore_and_roll_back(
        shell=h.shell,
        swapper=h.swapper,
        gate=h.pipeline.gate,
        previous=h.swapper.pointers.previous(),
        backup_id=snap,
        phrase=RESTORE_PHRASE,
        data_dir=tmp_path / "data",
        env={},
        deploy_id="rst-1",
    )
    assert result.ok, result.reason
    con = sqlite3.connect(state)
    assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 2
    con.close()
    assert list((tmp_path / "data").glob("state.sqlite.pre-restore-*"))
    assert not any(c["args"][1:3] == ["backup", "restore"] for c in h.shell.calls)
    assert h.app.up and h.app.sha == OLD


# ---- disk, pruning and plain files (CD-14, CD-37) -------------------------------------------


def test_too_little_disk_defers_before_the_build(tmp_path: Path) -> None:
    """REQ-OPS-CD-14: a build needs 10 GB free on the release drive."""
    h = make_harness(tmp_path)
    h.probe.disk_gb = 9.5
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred)
    assert outcome.blockers[0].kind == "disk"
    assert "9.5 GB free" in outcome.blockers[0].label
    assert h.builder.builds == []
    assert h.builder.pruned == []


def test_prune_keeps_the_running_previous_and_deployer_releases(tmp_path: Path) -> None:
    """REQ-OPS-CD-14: the last 5 releases plus the running, previous and
    deployer releases stay."""
    from stonks.autodeploy.contract import DEPLOYER_POINTER, DeployerPointer, ReleasePointer
    from stonks.autodeploy.files import write_json

    deployer, fallback = "e" * 40, "f" * 40
    h = make_harness(tmp_path)
    write_json(
        h.home / DEPLOYER_POINTER,
        DeployerPointer(
            sha=deployer,
            path=str(h.home / "releases" / deployer),
            previous=ReleasePointer(sha=fallback, path=str(h.home / "releases" / fallback)),
        ),
    )
    _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    keep, count = h.builder.pruned[-1]
    assert {NEW, OLD, deployer, fallback} <= keep
    assert count == 5


def _link(target: Path, link: Path) -> None:
    """A junction on Windows (no admin needed), a symlink elsewhere."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def test_a_link_in_the_deploy_home_stops_the_deploy(tmp_path: Path) -> None:
    """REQ-OPS-CD-37: the deploy home, its pointers and its history are
    plain files and folders. A junction there is named and nothing is built."""
    h = make_harness(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (h.home / "releases").mkdir(exist_ok=True)
    _link(elsewhere, h.home / "releases" / ("9" * 40))
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "aborted"
    assert "9999999" in (done.record.reason or "") and "link" in (done.record.reason or "")
    assert h.builder.builds == []
    assert h.app.notices[-1].critical
    assert elsewhere.is_dir()
