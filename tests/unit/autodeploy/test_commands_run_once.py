"""A Roll back or Restart command runs once, also when the deployer stops in
the middle of it (REQ-OPS-CD-26, CD-32, CD-34)."""

from __future__ import annotations

from pathlib import Path

import pytest

from stonks.autodeploy.contract import ControlAction
from stonks.autodeploy.control import new_command
from stonks.autodeploy.files import write_json
from stonks.autodeploy.pipeline import Deferred, DeployRequest, Done

from .harness import NEW, OLD, Harness, make_harness


class Reboot(BaseException):
    """The PC goes away: nothing after this line runs in the deployer."""


def _deployed(tmp_path: Path) -> Harness:
    h = make_harness(tmp_path)
    done = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(done, Done) and done.record.result == "deployed"
    return h


def _send(h: Harness, action: ControlAction) -> str:
    command = new_command(action, "ana", "bad numbers", h.clock.now())
    assert h.parts is not None
    h.parts.inbox.submit(command)
    return command.id


def _outcome(h: Harness, command_id: str):
    assert h.parts is not None
    return h.parts.inbox.outcome(command_id)


def _gate_breaks_once(h: Harness, monkeypatch: pytest.MonkeyPatch, error: BaseException) -> None:
    real, broken = h.pipeline.gate.run, []

    def run(*args, **kwargs):
        if not broken:
            broken.append(1)
            raise error
        return real(*args, **kwargs)

    monkeypatch.setattr(h.pipeline.gate, "run", run)


def test_a_rollback_cut_off_by_a_reboot_is_finished_and_not_run_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = _deployed(tmp_path)
    sent = _send(h, "rollback")
    _gate_breaks_once(h, monkeypatch, Reboot())
    with pytest.raises(Reboot):
        h.agent().tick()

    agent = h.agent()  # the deployer after the reboot
    agent.recover()
    assert h.current().sha == OLD
    done = _outcome(h, sent)
    assert done is not None and done.outcome == "done" and "rolled_back" in done.detail
    for _ in range(3):
        agent.tick()
    assert h.current().sha == OLD, "the bad release came back"
    assert h.results() == ["deployed", "rolled_back"]


def test_a_rollback_that_hits_an_error_is_finished_by_the_next_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The loop outlives an error, so no restart comes to finish the work."""
    h = _deployed(tmp_path)
    sent = _send(h, "rollback")
    _gate_breaks_once(h, monkeypatch, OSError("disk"))
    agent = h.agent()
    with pytest.raises(OSError, match="disk"):
        agent.tick()
    for _ in range(3):
        agent.tick()
    assert h.current().sha == OLD
    assert h.results() == ["deployed", "rolled_back"]
    done = _outcome(h, sent)
    assert done is not None and done.outcome == "done"


def test_a_restart_cut_off_by_a_reboot_restarts_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = make_harness(tmp_path)
    sent = _send(h, "restart")
    _gate_breaks_once(h, monkeypatch, Reboot())
    with pytest.raises(Reboot):
        h.agent().tick()
    agent = h.agent()
    agent.recover()
    agent.tick()
    assert h.app.events.count("exit requested") == 1
    assert h.results() == ["deployed"]
    done = _outcome(h, sent)
    assert done is not None and done.outcome == "done"


def test_a_command_cut_off_before_it_began_is_answered_and_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = _deployed(tmp_path)
    sent = _send(h, "rollback")

    def gone(*_args, **_kwargs):
        raise Reboot

    monkeypatch.setattr(h.pipeline, "manual_rollback", gone)
    with pytest.raises(Reboot):
        h.agent().tick()
    monkeypatch.undo()
    agent = h.agent()
    agent.recover()
    agent.tick()
    assert h.current().sha == NEW
    done = _outcome(h, sent)
    assert done is not None and done.outcome == "failed" and "send it again" in done.detail


def test_a_second_rollback_does_not_bring_the_bad_release_back(tmp_path: Path) -> None:
    """Two clicks on Roll back: after the first, the previous release is the
    one just left."""
    h = _deployed(tmp_path)
    first, second = _send(h, "rollback"), _send(h, "rollback")
    h.agent().tick()
    assert h.current().sha == OLD
    outcomes = {_outcome(h, first).outcome, _outcome(h, second).outcome}
    assert outcomes == {"done", "refused"}
    refused = h.pipeline.manual_rollback("ana", "again")
    assert isinstance(refused, Deferred) and NEW[:7] in refused.reason

    # Installed again on purpose, it can be rolled back again.
    again = h.pipeline.deploy(DeployRequest(sha=NEW, trigger="manual", actor="ana"))
    assert isinstance(again, Done) and again.record.result == "deployed"
    back = h.pipeline.manual_rollback("ana", "still bad")
    assert isinstance(back, Done) and h.current().sha == OLD


def test_a_dead_holder_without_a_journal_blocks_nothing(tmp_path: Path) -> None:
    """A reboot during a retry of the previous release leaves the lock and no
    journal: the next command works at once, not after two hours."""
    h = _deployed(tmp_path)
    write_json(
        h.home / "deploy.lock",
        {"pid": 4242, "deploy_id": "dep-x-retry1", "started_at": h.clock.now().isoformat()},
    )
    sent = _send(h, "rollback")
    h.agent().tick()
    done = _outcome(h, sent)
    assert done is not None and done.outcome == "done", done
    assert h.current().sha == OLD
