"""The previous release failed its gate too: the deployer alerts and tries it
again with backoff (REQ-OPS-CD-21)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from stonks.autodeploy.contract import STATE_FILE, STOP_FILE, DeployState, Migrations
from stonks.autodeploy.files import read_model
from stonks.autodeploy.pipeline import DeployRequest, Done
from stonks.autodeploy.retry import RetryStore, retry_wait

from .fakes import ReleaseBehaviour
from .harness import NEW, NEWER, OLD, Harness, make_harness


def _both_fail(tmp_path: Path) -> Harness:
    h = make_harness(tmp_path)
    h.app.behaviours[NEW] = ReleaseBehaviour(mode="crash")
    h.app.behaviours[OLD] = ReleaseBehaviour(mode="crash")
    done = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(done, Done) and done.record.result == "failed_down"
    assert not done.record.migrations_applied
    return h


def _alerts(h: Harness) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in (h.home / "outbox").glob("*.json"))


def test_the_wait_doubles_up_to_its_cap() -> None:
    waits = [retry_wait(n, first_minutes=5, max_minutes=60) for n in range(6)]
    assert waits == [timedelta(minutes=m) for m in (5, 10, 20, 40, 60, 60)]


def test_a_failed_rollback_alerts_and_is_queued_for_a_retry(tmp_path: Path) -> None:
    h = _both_fail(tmp_path)
    assert '"critical": true' in _alerts(h)
    assert "tries the previous version again in 5 minutes" in _alerts(h)
    retry = RetryStore(h.home).get()
    assert retry is not None and retry.attempts == 0
    assert retry.previous.sha == OLD and retry.failed.sha == NEW
    assert retry.next_at == h.clock.now() + timedelta(minutes=5)
    assert h.current().sha == OLD


def test_the_retries_back_off_and_stop_once_the_previous_release_passes(tmp_path: Path) -> None:
    h = _both_fail(tmp_path)
    agent = h.agent()  # a restarted deployer: what is left to try is on disk
    agent.tick()
    assert RetryStore(h.home).get().attempts == 0  # not due yet
    state = read_model(h.home / STATE_FILE, DeployState)
    assert state is not None and state.phase == "failed_down"
    assert any("previous version" in b.label for b in state.blockers)

    gaps = []
    for attempts in (1, 2, 3):
        h.clock.advance((RetryStore(h.home).get().next_at - h.clock.now()).total_seconds())
        agent.tick()
        retry = RetryStore(h.home).get()
        assert retry is not None and retry.attempts == attempts
        gaps.append(round((retry.next_at - h.clock.now()).total_seconds() / 60))
    assert gaps == [10, 20, 40]
    assert h.results().count("rolled_back") == 0

    h.app.behaviours[OLD] = ReleaseBehaviour()  # whatever broke it is over
    h.clock.advance(41 * 60)
    # The launcher of the fake stays in its crash backoff until a new start.
    h.app.begin_start(OLD, 1, phase="db_init")
    agent.tick()
    assert RetryStore(h.home).get() is None
    assert h.app.up and h.app.sha == OLD
    current = h.current()
    assert current.sha == OLD and current.await_release is None
    assert h.app.released, "held work resumes"
    assert h.results()[-1] == "rolled_back"
    assert h.app.notices[-1].kind == "rolled_back"
    assert h.runner.force_stops == []
    before = h.results()
    agent.tick()
    assert h.results() == before


def test_a_previous_release_the_launcher_brought_up_is_seen_at_once(tmp_path: Path) -> None:
    """No need to wait for the next try when the app already serves."""
    h = _both_fail(tmp_path)
    agent = h.agent()
    agent.tick()
    h.app.behaviours[OLD] = ReleaseBehaviour()
    h.app.begin_start(OLD, 1)
    h.clock.sleep(2)
    assert h.app.up
    agent.tick()
    assert RetryStore(h.home).get() is None
    assert h.results()[-1] == "rolled_back"


def test_a_fix_that_installs_ends_the_retries(tmp_path: Path) -> None:
    h = _both_fail(tmp_path)
    done = h.pipeline.deploy(DeployRequest(sha=NEWER))
    assert isinstance(done, Done) and done.record.result == "deployed", done
    assert RetryStore(h.home).get() is None


def test_never_retried_after_a_migration_or_behind_stop(tmp_path: Path) -> None:
    """REQ-OPS-CD-22: an older release never starts on a migrated store."""
    h = make_harness(tmp_path)
    h.builder.migrations[NEW] = Migrations(state=["001_init", "068_drain"], lake=["001_init"])
    h.app.behaviours[NEW] = ReleaseBehaviour(mode="crash")
    (tmp_path / "data").mkdir(exist_ok=True)
    import sqlite3

    con = sqlite3.connect(tmp_path / "data" / "state.sqlite")
    con.execute("CREATE TABLE t (x)")
    con.close()
    done = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(done, Done) and done.record.migrations_applied
    assert RetryStore(h.home).get() is None

    (tmp_path / "b").mkdir()
    other = _both_fail(tmp_path / "b")
    (other.home / STOP_FILE).write_text("the owner works on it", encoding="utf-8")
    agent = other.agent()
    other.clock.advance(3600)
    agent.tick()
    retry = RetryStore(other.home).get()
    assert retry is not None and retry.attempts == 0
