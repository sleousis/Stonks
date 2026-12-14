"""The deployer moves onto its own new code (REQ-OPS-CD-35, CD-63).

The 2026-12-12 incident: the deployer at 93d8db0 deployed 142b561 and
6e8ff20, both changing ``src/stonks/autodeploy/``, and never handed over.
Its self-check call put ``--home`` after the subcommand, so argparse
refused it (exit 2), the hand-over failed, and the reason was dropped.
"""

from __future__ import annotations

from pathlib import Path

from stonks.autodeploy import cli
from stonks.autodeploy.contract import (
    CURRENT_POINTER,
    DEPLOYER_POINTER,
    SELF_UPDATE_EXIT_CODE,
    STATE_FILE,
    DeployState,
    ReleasePointer,
)
from stonks.autodeploy.files import read_model, write_json
from stonks.autodeploy.pipeline import DeployRequest
from stonks.autodeploy.selfupdate import SelfUpdate
from stonks.autodeploy.system import RunResult

from .fakes import FakeShell
from .harness import NEW, OLD, make_harness

#: The commit the deployer itself was built from, older than the app's.
MINE = "9" * 40


def _point_deployer(home: Path, sha: str = MINE) -> None:
    write_json(home / DEPLOYER_POINTER, {"sha": sha, "path": str(home / "deployer" / sha)})


def _self_checks(shell: FakeShell) -> list[list[str]]:
    return [c for c in shell.commands() if "self-check" in c]


def test_the_self_check_call_parses_with_the_real_cli(tmp_path: Path) -> None:
    """The root cause: ``--home`` belongs before the subcommand."""
    shell = FakeShell()
    update = SelfUpdate(tmp_path, shell)
    update.check(ReleasePointer(sha=NEW, path=str(tmp_path / "new")))
    args = shell.commands()[-1]
    assert args[1:3] == ["-m", "stonks.autodeploy"]
    parsed = cli._parser().parse_args(args[3:])
    assert parsed.command == "self-check"
    assert parsed.home == tmp_path


def test_a_crashing_self_check_is_a_failed_check_not_an_error(tmp_path: Path) -> None:
    shell = FakeShell()

    def boom(*_a, **_k) -> RunResult:
        raise OSError("python.exe not found")

    shell.on(lambda a: "self-check" in a, boom)
    ok, detail = SelfUpdate(tmp_path, shell).check(ReleasePointer(sha=NEW, path="x"))
    assert not ok and "python.exe not found" in detail


def test_the_diff_base_is_the_deployers_own_commit(tmp_path: Path) -> None:
    """The app moved OLD -> NEW without a deployer change, but the deployer
    still runs MINE, older than OLD: it must update."""
    h = make_harness(tmp_path)
    h.mirror.order.insert(0, MINE)
    _point_deployer(h.home)
    h.mirror.paths[(OLD, NEW)] = ["src/stonks/app/x.py"]
    h.mirror.paths[(MINE, NEW)] = ["src/stonks/autodeploy/pipeline.py"]
    done = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert done.self_update  # type: ignore[union-attr]
    pointer = h.pipeline.selfupdate.current()
    assert pointer is not None and pointer.sha == NEW
    assert pointer.previous is not None and pointer.previous.sha == MINE
    last = h.pipeline.selfupdate.status()
    assert last.last is not None and last.last.result == "updated"
    assert last.last.from_sha == MINE and last.last.to_sha == NEW
    assert last.last_updated_at is not None


def test_a_failed_self_check_is_recorded_with_its_reason(tmp_path: Path) -> None:
    h = make_harness(tmp_path)
    _point_deployer(h.home, OLD)
    h.mirror.paths[(OLD, NEW)] = ["src/stonks/autodeploy/agent.py"]
    h.shell.on(lambda a: "self-check" in a, RunResult(1, "", "import agent: boom"))
    done = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert not done.self_update  # type: ignore[union-attr]
    last = h.pipeline.selfupdate.status().last
    assert last is not None and last.result == "failed"
    assert last.reason is not None and "boom" in last.reason
    assert h.pipeline.selfupdate.current().sha == OLD  # type: ignore[union-attr]


def test_admins_hear_once_that_a_new_deployer_failed_its_check(tmp_path: Path) -> None:
    """REQ-OPS-CD-35: the current deployer stays and admins are told."""
    h = make_harness(tmp_path)
    h.mirror.order.insert(0, MINE)
    _point_deployer(h.home)
    h.mirror.paths[(MINE, OLD)] = ["src/stonks/autodeploy/selfupdate.py"]
    h.shell.on(lambda a: "self-check" in a, RunResult(1, "", "import agent: boom"))
    agent = h.agent()
    for _ in range(3):
        agent.tick()
        h.clock.advance(30)
    alerts = [n for n in h.app.notices if n.kind == "deployer_fallback"]
    assert len(alerts) == 1 and alerts[0].critical
    assert "boom" in (alerts[0].reason or "") and "keeps running" in (alerts[0].reason or "")
    assert h.pipeline.selfupdate.current().sha == MINE  # type: ignore[union-attr]


def test_a_deploy_without_deployer_changes_is_recorded_as_not_needed(tmp_path: Path) -> None:
    h = make_harness(tmp_path)
    _point_deployer(h.home, OLD)
    h.mirror.paths[(OLD, NEW)] = ["src/stonks/app/x.py"]
    done = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert not done.self_update  # type: ignore[union-attr]
    last = h.pipeline.selfupdate.status().last
    assert last is not None and last.result == "not_needed"
    assert _self_checks(h.shell) == []


def test_the_agent_catches_up_when_it_lags_the_running_app(tmp_path: Path) -> None:
    """A hand-over missed earlier (failed, or by an older deployer) is made
    up between deploys, once per running release."""
    h = make_harness(tmp_path)
    h.mirror.order.insert(0, MINE)
    _point_deployer(h.home)
    h.mirror.paths[(MINE, OLD)] = ["src/stonks/autodeploy/selfupdate.py"]
    agent = h.agent()
    agent.tick()
    assert agent.exit_code == SELF_UPDATE_EXIT_CODE
    pointer = h.pipeline.selfupdate.current()
    assert pointer is not None and pointer.sha == OLD
    assert pointer.previous is not None and pointer.previous.sha == MINE


def test_a_failed_catch_up_is_tried_once_and_warns(tmp_path: Path) -> None:
    h = make_harness(tmp_path)
    h.mirror.order.insert(0, MINE)
    _point_deployer(h.home)
    h.mirror.paths[(MINE, OLD)] = ["src/stonks/autodeploy/selfupdate.py"]
    h.shell.on(lambda a: "self-check" in a, RunResult(1, "", "import agent: boom"))
    agent = h.agent()
    for _ in range(3):
        agent.tick()
        h.clock.advance(30)
    assert agent.exit_code is None
    assert len(_self_checks(h.shell)) == 1
    state = read_model(h.home / STATE_FILE, DeployState)
    assert state is not None
    info = state.deployer
    assert info.sha == MINE and info.started_at is not None
    assert info.last_update is not None and info.last_update.result == "failed"
    assert info.warning is not None
    assert MINE[:7] in info.warning and OLD[:7] in info.warning


def test_no_warning_when_the_deployer_code_did_not_change(tmp_path: Path) -> None:
    h = make_harness(tmp_path)
    h.mirror.order.insert(0, MINE)
    _point_deployer(h.home)
    h.mirror.paths[(MINE, OLD)] = ["src/stonks/app/x.py"]
    agent = h.agent()
    agent.tick()
    assert agent.exit_code is None
    state = read_model(h.home / STATE_FILE, DeployState)
    assert state is not None and state.deployer.warning is None
    assert state.deployer.sha == MINE


def test_a_fallback_after_a_hand_over_is_reported_not_retried(tmp_path: Path) -> None:
    """The supervisor put MINE back after the new copy crashed: no loop."""
    h = make_harness(tmp_path)
    h.mirror.order.insert(0, MINE)
    h.mirror.paths[(MINE, OLD)] = ["src/stonks/autodeploy/selfupdate.py"]
    _point_deployer(h.home)
    update = h.pipeline.selfupdate
    current = read_model(h.home / CURRENT_POINTER, ReleasePointer)
    assert current is not None
    assert update.hand_over(current)[0]
    update.record_outcome(MINE, OLD, "updated", None)
    _point_deployer(h.home)  # what supervisor.ps1 writes on its fallback
    agent = h.agent()
    agent.tick()
    assert agent.exit_code is None
    assert len(_self_checks(h.shell)) == 1
    state = read_model(h.home / STATE_FILE, DeployState)
    assert state is not None and state.deployer.last_update is not None
    assert state.deployer.last_update.result == "failed"
    assert "put back" in (state.deployer.last_update.reason or "")


def test_status_prints_the_deployer_build_and_its_warning(tmp_path: Path, capsys) -> None:
    h = make_harness(tmp_path)
    h.mirror.order.insert(0, MINE)
    _point_deployer(h.home)
    h.mirror.paths[(MINE, OLD)] = ["src/stonks/autodeploy/selfupdate.py"]
    h.shell.on(lambda a: "self-check" in a, RunResult(1, "", "import agent: boom"))
    h.agent().tick()
    assert cli._status(h.home, as_json=False) == 0
    out = capsys.readouterr().out
    assert f"deployer {MINE[:7]}" in out
    assert "self-update failed" in out and "boom" in out
    assert "warning:" in out


def test_never_moves_back_onto_an_older_deployer(tmp_path: Path) -> None:
    """install.ps1 can build a deployer newer than the running app: no
    catch-up back onto the app's older copy, and no warning."""
    h = make_harness(tmp_path)
    _point_deployer(h.home, NEW)  # NEW comes after OLD, the running app
    h.mirror.paths[(NEW, OLD)] = ["src/stonks/autodeploy/selfupdate.py"]
    agent = h.agent()
    agent.tick()
    assert agent.exit_code is None
    assert _self_checks(h.shell) == []
    state = read_model(h.home / STATE_FILE, DeployState)
    assert state is not None and state.deployer.warning is None
    last = h.pipeline.selfupdate.status().last
    assert last is not None and last.result == "skipped"
    assert "newer" in (last.reason or "")
