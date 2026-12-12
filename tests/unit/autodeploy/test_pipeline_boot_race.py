"""A deploy that meets an app still starting, and a rollback onto the
release already serving (the 2026-12-12 boot race).

That morning the PC booted, the launcher started the running release
(``db init`` for five minutes, then ``serve`` before it bound its port) and
the deployer began a deploy at the same time. Readiness saw no app and a
free port, so the deploy switched the pointer without a drain or a restart,
the gate waited 600 s for a release nobody started, and the rollback then
drained the healthy app to start the release it already ran.
"""

from __future__ import annotations

from pathlib import Path

from stonks.autodeploy.contract import Readiness
from stonks.autodeploy.files import read_lines
from stonks.autodeploy.journal import JournalEntry
from stonks.autodeploy.pipeline import Deferred, DeployRequest, Done
from stonks.autodeploy.rehearsal import RehearsalResult

from .harness import NEW, OLD, make_harness


def _done(outcome) -> Done:
    assert isinstance(outcome, Done), outcome
    return outcome


def _journal(home: Path) -> list[JournalEntry]:
    return list(read_lines(home / "journal.prev.jsonl", JournalEntry))


def test_a_deploy_defers_while_the_app_runs_its_db_init(tmp_path: Path) -> None:
    """A deploy that begins while the launcher runs ``db init`` builds
    nothing and switches nothing: it is put off with a plain reason."""
    h = make_harness(tmp_path)
    h.app.begin_start(OLD, seconds=300)
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred), outcome
    assert "still starting" in outcome.reason
    assert outcome.blockers and "still starting" in outcome.blockers[0].label
    assert h.builder.builds == []
    assert h.current().sha == OLD

    # Once it serves, the next pass drains it and restarts it onto the new release.
    h.clock.sleep(300)
    assert h.app.up and h.app.sha == OLD
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "deployed"
    events = h.app.events
    assert events.index("drain deploy long_jobs=wait") < events.index("exit requested")
    assert events.index("exit requested") < events.index(f"start {NEW[:7]}")
    assert h.app.sha == NEW and h.current().sha == NEW


def test_an_app_starting_at_the_swap_is_waited_for_then_drained_and_restarted(
    tmp_path: Path,
) -> None:
    """The morning's sequence: the app comes up while the release builds,
    so at the drain step the launcher says ``serving`` but the port is still
    free. The deploy waits for it, then drains it and restarts it onto the
    new release before the gate."""
    h = make_harness(tmp_path)
    rehearse = h.rehearsal.run

    def rehearse_while_booting(release: Path, sha: str) -> RehearsalResult:
        h.app.begin_start(OLD, seconds=140, phase="serving")
        return rehearse(release, sha)

    h.rehearsal.run = rehearse_while_booting  # type: ignore[method-assign]
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "deployed", done.record.reason
    events = h.app.events
    assert events.index(f"boot {OLD[:7]}") < events.index("drain deploy long_jobs=wait")
    assert events.index("exit requested") < events.index(f"start {NEW[:7]}")
    assert h.app.sha == NEW and h.current().sha == NEW
    waits = [e for e in _journal(h.home) if e.step == "readiness" and e.data.get("waiting")]
    assert waits and "still starting" in waits[0].data["waiting"]
    assert all(e.step != "rollback" for e in _journal(h.home))


def test_an_app_that_keeps_starting_defers_the_deploy_with_its_reason(tmp_path: Path) -> None:
    """The wait is bounded: past it the deploy is put off, the pointers stay,
    and the journal and the status keep the plain reason."""
    h = make_harness(tmp_path)
    rehearse = h.rehearsal.run
    limit = h.settings.db_init_timeout_seconds + h.settings.health_timeout_seconds

    def rehearse_while_booting(release: Path, sha: str) -> RehearsalResult:
        h.app.begin_start(OLD, seconds=limit + 600)
        return rehearse(release, sha)

    h.rehearsal.run = rehearse_while_booting  # type: ignore[method-assign]
    outcome = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(outcome, Deferred), outcome
    assert "still starting" in outcome.reason
    assert h.current().sha == OLD
    assert not any(e.startswith("drain") for e in h.app.events)
    journal = _journal(h.home)
    fails = [e for e in journal if e.step == "readiness" and e.event == "fail"]
    assert fails and "still starting" in fails[0].data["reason"]
    finished = [e for e in journal if e.step == "finished"]
    assert finished[-1].data["result"] == "deferred"
    assert "still starting" in finished[-1].data["reason"]

    # Later it serves: the deploy goes through without a second rehearsal.
    h.rehearsal.run = rehearse  # type: ignore[method-assign]
    h.clock.sleep(limit + 600)
    assert h.app.up
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result == "deployed"
    assert h.app.sha == NEW


def test_rollback_onto_the_release_already_serving_does_not_restart_it(tmp_path: Path) -> None:
    """The deployer recovers a deploy whose pointer moved while the app kept
    serving the old release. The gate fails, and the rollback finds the
    previous release already serving and healthy: it restores the pointers
    and leaves the app running."""
    h = make_harness(tmp_path)
    old = h.current()
    info = h.builder.build(NEW)
    new = h.builder.pointer(info).model_copy(update={"await_release": "dep-z"})
    h.swapper.pointers.switch(new, old)  # the app still serves OLD (start 1)
    j = h.journal
    j.write(
        "dep-z",
        "plan",
        "start",
        h.clock.now(),
        sha=NEW,
        kind="deploy",
        old=old.model_dump(mode="json"),
    )
    j.write("dep-z", "swap", "start", h.clock.now())
    j.write(
        "dep-z",
        "swap",
        "end",
        h.clock.now(),
        release=new.model_dump(mode="json"),
        baseline=1,
        exit_at=h.clock.now().isoformat(),
    )
    done = h.pipeline.recover()
    assert done is not None and done.record.result == "rolled_back"
    assert not any(e.startswith("drain") for e in h.app.events)
    assert "exit requested" not in h.app.events
    assert h.app.starts == 0 and h.app.up and h.app.sha == OLD
    current = h.current()
    assert current is not None and current.sha == OLD and current.await_release is None
    rollback = [e for e in _journal(h.home) if e.step == "rollback" and e.event == "end"]
    assert rollback and rollback[0].data.get("already_serving") is True


def test_manual_rollback_onto_the_release_already_serving_only_moves_the_pointers(
    tmp_path: Path,
) -> None:
    h = make_harness(tmp_path)
    old = h.current()
    info = h.builder.build(NEW)
    h.swapper.pointers.switch(h.builder.pointer(info), old)  # the app still serves OLD
    done = _done(h.pipeline.manual_rollback("ana", "back"))
    assert done.record.result == "rolled_back"
    assert not any(e.startswith("drain") for e in h.app.events)
    assert h.app.starts == 0 and h.app.sha == OLD
    assert h.current().sha == OLD


def test_the_gate_wants_the_new_sha_from_a_launched_release(tmp_path: Path) -> None:
    """A release the launcher started must report its own sha: an app that
    names none is not taken as the new release."""
    h = make_harness(tmp_path)
    original = h.app.readiness

    def no_sha() -> Readiness:
        return original().model_copy(update={"sha": None})

    h.app.readiness = no_sha  # type: ignore[method-assign]
    done = _done(h.pipeline.deploy(DeployRequest(sha=NEW)))
    assert done.record.result != "deployed"
    assert "does not report" in (done.record.reason or "")
