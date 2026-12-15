"""The deployer loop: detect, quiet period, checks, fallback, docs-only,
pause and the inbox (REQ-OPS-CD-2 to CD-6, CD-11, CD-26, CD-31)."""

from __future__ import annotations

from pathlib import Path

from stonks.autodeploy.contract import STATE_FILE, Blocker, DeployState, Migrations
from stonks.autodeploy.control import new_command
from stonks.autodeploy.files import read_model

from .harness import NEW, NEWER, NEWEST, OLD, make_harness


def _ticks(agent, h, count: int, seconds: float = 30) -> None:
    for _ in range(count):
        agent.tick()
        h.clock.advance(seconds)


def test_burst_of_merges_deploys_only_the_newest_after_quiet(tmp_path: Path) -> None:
    """REQ-OPS-CD-4: one build and one restart for a burst; the others superseded."""
    h = make_harness(tmp_path)
    agent = h.agent()
    for sha in (NEW, NEWER, NEWEST):
        h.remote.value = sha
        agent.tick()
        h.clock.advance(40)
        assert h.builder.builds == []
    h.checks.green(NEWEST)
    _ticks(agent, h, 4)
    assert h.builder.builds == [NEWEST]
    assert h.current().sha == NEWEST
    assert h.results().count("superseded") == 2
    assert h.results()[-1] == "deployed"
    # Nothing more to do afterwards.
    _ticks(agent, h, 3)
    assert h.builder.builds == [NEWEST]


def test_waits_for_every_required_check_on_main(tmp_path: Path) -> None:
    """REQ-OPS-CD-2, CD-3: pending checks are shown, nothing deploys."""
    h = make_harness(tmp_path)
    agent = h.agent()
    h.remote.value = NEW
    h.checks.set(NEW, test="success", ui="success", e2e="pending")
    _ticks(agent, h, 6)
    assert h.builder.builds == []
    state = read_model(h.home / STATE_FILE, DeployState)
    assert state is not None and state.phase == "waiting_checks"
    assert state.checks == {"test": "success", "ui": "success", "e2e": "pending"}
    h.checks.green(NEW)
    _ticks(agent, h, 1)
    assert h.builder.builds == [NEW]


def test_missing_check_times_out_and_skips(tmp_path: Path) -> None:
    """REQ-OPS-CD-2: a check that never reports skips the commit after 60 min."""
    h = make_harness(tmp_path)
    agent = h.agent()
    h.remote.value = NEW
    h.checks.set(NEW, test="success", ui="success")
    _ticks(agent, h, 1)
    h.clock.advance(61 * 60)
    _ticks(agent, h, 1)
    assert "skipped" in h.results()
    assert h.builder.builds == []


def test_red_head_skips_and_deploys_the_newest_green_older_commit(tmp_path: Path) -> None:
    """REQ-OPS-CD-5."""
    h = make_harness(tmp_path)
    agent = h.agent()
    h.remote.value = NEWEST
    h.checks.green(NEW)
    h.checks.set(NEWER, test="success", ui="success", e2e="cancelled")
    h.checks.set(NEWEST, test="failure", ui="success", e2e="success")
    _ticks(agent, h, 6)
    assert h.builder.builds == [NEW]
    assert h.current().sha == NEW
    skipped = [r for r in h.history.recent(20) if r.result == "skipped"]
    assert skipped and skipped[0].sha == NEWEST and "check test failed" in (skipped[0].reason or "")
    assert any(n.kind == "skipped" for n in h.app.notices)


def test_red_head_with_no_green_fallback_deploys_once_its_rerun_passes(
    tmp_path: Path,
) -> None:
    """REQ-OPS-CD-5: a skipped head's checks are read again on later polls."""
    h = make_harness(tmp_path)
    agent = h.agent()
    h.remote.value = NEW
    h.checks.set(NEW, test="success", ui="success", e2e="failure")
    _ticks(agent, h, 6)
    assert h.builder.builds == [] and "skipped" in h.results()
    h.checks.set(NEW, test="success", ui="success", e2e="pending")
    _ticks(agent, h, 2)
    assert h.builder.builds == []
    h.checks.green(NEW)
    _ticks(agent, h, 2)
    assert h.builder.builds == [NEW] and h.current().sha == NEW


def test_skipped_head_still_deploys_after_its_fallback_went_in(tmp_path: Path) -> None:
    """REQ-OPS-CD-5: installing the newest green older commit must not drop
    the red head. When its re-run passes it goes in without a new merge."""
    h = make_harness(tmp_path)
    agent = h.agent()
    h.remote.value = NEWEST
    h.checks.green(NEW)
    h.checks.set(NEWER, test="success", ui="success", e2e="cancelled")
    h.checks.set(NEWEST, test="success", ui="success", e2e="failure")
    _ticks(agent, h, 6)
    assert h.builder.builds == [NEW] and h.current().sha == NEW
    h.checks.green(NEWEST)
    _ticks(agent, h, 4)
    assert h.builder.builds == [NEW, NEWEST]
    assert h.current().sha == NEWEST
    # Once in, nothing more happens.
    _ticks(agent, h, 3)
    assert h.builder.builds == [NEW, NEWEST]


def test_skipped_head_still_deploys_after_a_docs_only_fallback(tmp_path: Path) -> None:
    h = make_harness(tmp_path)
    agent = h.agent()
    h.mirror.paths[(OLD, NEW)] = ["docs/deploy.md"]
    h.remote.value = NEWER
    h.checks.green(NEW)
    h.checks.set(NEWER, test="success", ui="success", e2e="failure")
    _ticks(agent, h, 6)
    assert h.builder.builds == [] and "no_runtime_change" in h.results()
    h.checks.green(NEWER)
    _ticks(agent, h, 4)
    assert h.builder.builds == [NEWER] and h.current().sha == NEWER


def test_docs_only_change_restarts_nothing(tmp_path: Path) -> None:
    """REQ-OPS-CD-6."""
    h = make_harness(tmp_path)
    agent = h.agent()
    h.mirror.paths[(OLD, NEW)] = ["docs/deploy.md", "README.md", ".github/workflows/ci.yml"]
    h.remote.value = NEW
    h.checks.green(NEW)
    _ticks(agent, h, 6)
    assert h.builder.builds == []
    assert h.results() == ["no_runtime_change"]
    assert h.app.events == []


def test_pause_stops_deploys_but_not_detection(tmp_path: Path) -> None:
    """REQ-OPS-CD-31."""
    h = make_harness(tmp_path)
    agent = h.agent()
    h.parts.inbox.submit(new_command("pause", "ana", "family dinner demo", h.clock.now()))
    h.remote.value = NEW
    h.checks.green(NEW)
    _ticks(agent, h, 6)
    assert h.builder.builds == []
    state = read_model(h.home / STATE_FILE, DeployState)
    assert state.paused is not None and state.paused.by == "ana"
    assert [w.sha for w in state.waiting] == [NEW]
    # A new agent (a deployer restart) still sees the pause.
    again = h.agent()
    _ticks(again, h, 2)
    assert h.builder.builds == []
    h.parts.inbox.submit(new_command("resume", "ana", "", h.clock.now()))
    _ticks(again, h, 2)
    assert h.builder.builds == [NEW]
    assert [n.kind for n in h.app.notices][:2] == ["paused", "resumed"]


def test_deploy_now_skips_the_quiet_period(tmp_path: Path) -> None:
    """REQ-OPS-CD-11."""
    h = make_harness(tmp_path, quiet_seconds=3600)
    agent = h.agent()
    h.remote.value = NEW
    h.checks.green(NEW)
    agent.tick()
    assert h.builder.builds == []
    command = new_command("deploy_now", "ana", "hotfix", h.clock.now())
    h.parts.inbox.submit(command)
    agent.tick()
    assert h.builder.builds == [NEW]
    record = h.history.recent(1)[0]
    assert record.trigger == "manual" and record.actor == "ana"
    assert h.parts.inbox.outcome(command.id).outcome == "done"


def test_deploy_now_tells_the_admins_at_once_inside_the_6_hour_limit(tmp_path: Path) -> None:
    """REQ-OPS-CD-11: an automatic deferral is told once per 6 hours; a
    Deploy now that is put off is told at once, and still drained first."""
    h = make_harness(tmp_path, quiet_seconds=0)
    agent = h.agent()
    h.app.drain_mode = "busy"
    h.remote.value = NEW
    h.checks.green(NEW)
    _ticks(agent, h, 1)
    deferred = [n for n in h.app.notices if n.kind == "deferred"]
    assert len(deferred) == 1
    h.clock.advance(600)  # past the drain retry wait, well inside 6 hours
    h.parts.inbox.submit(new_command("deploy_now", "ana", "hotfix", h.clock.now()))
    agent.tick()
    assert len([n for n in h.app.notices if n.kind == "deferred"]) == 2
    assert len([e for e in h.app.events if e.startswith("drain deploy")]) == 2
    assert h.runner.force_stops == []


def test_manual_action_during_a_deploy_is_refused(tmp_path: Path) -> None:
    """REQ-OPS-CD-32."""
    h = make_harness(tmp_path)
    agent = h.agent()
    h.probe.alive.add(4242)
    (h.home / "deploy.lock").write_text(
        '{"pid": 4242, "deploy_id": "dep-1", "started_at": "2026-12-06T12:00:00+00:00", "step": "draining"}',
        encoding="utf-8",
    )
    command = new_command("restart", "ana", "x", h.clock.now())
    agent.handle(command)
    done = h.parts.inbox.outcome(command.id)
    assert done.outcome == "refused" and "draining" in done.detail


def test_deferral_notice_once_per_blocker_every_6_hours(tmp_path: Path) -> None:
    """REQ-OPS-CD-8."""
    h = make_harness(tmp_path)
    agent = h.agent()
    h.app.blockers = [Blocker(kind="lab_run", label="lab run 'Momentum' is running")]
    h.remote.value = NEW
    h.checks.green(NEW)
    _ticks(agent, h, 20, seconds=60)
    deferred = [n for n in h.app.notices if n.kind == "deferred"]
    assert len(deferred) == 1
    assert h.results().count("deferred") == 1
    h.clock.advance(6 * 3600)
    _ticks(agent, h, 1)
    assert len([n for n in h.app.notices if n.kind == "deferred"]) == 2
    h.app.blockers = []
    _ticks(agent, h, 1)
    assert h.current().sha == NEW


def test_a_failed_backup_is_not_repeated_for_every_new_merge(tmp_path: Path) -> None:
    """REQ-OPS-CD-18: on 2026-12-14 three merges drained the app for an hour
    each, for the same backup. Now the wait outlives a new merge and a restart
    of the deployer, and only Deploy now skips it."""
    h = make_harness(tmp_path, quiet_seconds=0, backup_retry_minutes=60)
    lake = Migrations(state=["001_init"], lake=["001_init", "002_more"])
    for sha in (NEW, NEWER, NEWEST):
        h.builder.migrations[sha] = lake
        h.checks.green(sha)
    h.app.backup_fails = True

    def drains() -> int:
        return len([e for e in h.app.events if e.startswith("drain deploy")])

    agent = h.agent()
    h.remote.value = NEW
    _ticks(agent, h, 4)
    assert drains() == 1 and h.results().count("aborted") == 1
    h.remote.value = NEWER
    _ticks(agent, h, 60)  # half an hour of polls
    assert drains() == 1
    state = read_model(h.home / STATE_FILE, DeployState)
    assert state is not None and state.phase == "deferred"
    assert state.blockers[0].kind == "backup" and "trying again after" in state.blockers[0].label

    agent = h.agent()  # the deployer restarted
    _ticks(agent, h, 4)
    assert drains() == 1
    h.clock.advance(3600)
    _ticks(agent, h, 1)
    assert drains() == 2
    h.remote.value = NEWEST
    h.app.backup_fails = False
    h.parts.inbox.submit(new_command("deploy_now", "ana", "the disk was freed", h.clock.now()))
    _ticks(agent, h, 3)
    assert h.current().sha in (NEWER, NEWEST)


def test_missing_deploy_token_blocks_with_a_sentence(tmp_path: Path) -> None:
    """REQ-OPS-CD-16."""
    h = make_harness(tmp_path)
    h.app.has_token = False
    agent = h.agent()
    h.remote.value = NEW
    h.checks.green(NEW)
    _ticks(agent, h, 6)
    state = read_model(h.home / STATE_FILE, DeployState)
    assert state.blockers[0].kind == "config"
    assert h.builder.builds == []


def test_github_outage_keeps_the_app_running(tmp_path: Path) -> None:
    """REQ-OPS-CD-7."""
    from stonks.autodeploy.http import HttpUnavailable

    h = make_harness(tmp_path)
    agent = h.agent()

    def down() -> str:
        raise HttpUnavailable("dns")

    h.remote.head = down  # type: ignore[method-assign]
    _ticks(agent, h, 3)
    state = read_model(h.home / STATE_FILE, DeployState)
    assert state.github_problem and "GitHub unreachable" in state.github_problem
    assert h.app.up and h.app.events == []


def _told(h) -> list[tuple[str, str, str]]:
    """What the deployer told admins: (how it went, kind, reason). The app
    is closing, so a notice goes by Telegram or waits in the outbox."""
    told: list[tuple[str, str, str]] = []
    real = h.parts.notifier.send

    def spy(notice):
        how = real(notice)
        told.append((how, notice.kind, notice.reason or ""))
        return how

    h.parts.notifier.send = spy
    return told


def test_an_app_stuck_in_its_exit_alerts_admins(tmp_path: Path) -> None:
    """REQ-OPS-CD-19: told at once, whatever notice went out before."""
    h = make_harness(tmp_path)
    agent = h.agent()
    told = _told(h)
    h.app.exit_lag = 86_400
    h.remote.value = NEW
    h.checks.green(NEW)
    _ticks(agent, h, 60, seconds=60)
    stuck = [(how, kind) for how, kind, why in told if "still running 60 s after" in why]
    assert stuck and set(stuck) == {("queued", "deferred")}
    assert h.current().sha == OLD and h.runner.force_stops == []


def test_a_restart_stuck_in_its_exit_alerts_admins(tmp_path: Path) -> None:
    """REQ-OPS-CD-19: the person who pressed Restart is not the only one told."""
    h = make_harness(tmp_path)
    agent = h.agent()
    told = _told(h)
    h.app.exit_lag = 86_400
    command = new_command("restart", "ana", "x", h.clock.now())
    h.parts.inbox.submit(command)
    agent.tick()
    assert h.parts.inbox.outcome(command.id).outcome == "refused"
    assert [(how, kind) for how, kind, _ in told] == [("queued", "deferred")]
    assert "still running 60 s after" in told[0][2]
