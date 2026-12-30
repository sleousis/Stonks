"""The deployer ends itself when it hangs, and its supervisor starts it
again (REQ-OPS-CD-33)."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

from stonks.autodeploy import watchdog as wd
from stonks.autodeploy.agent import build_parts
from stonks.autodeploy.contract import HUNG_EXIT_CODE
from stonks.autodeploy.system import Machine, RealSystemProbe
from stonks.autodeploy.watchdog import Watchdog

from .fakes import FakeClock, FakeHttp, FakeProbe, FakeShell
from .harness import make_harness
from .launchers import HIDDEN


def test_quiet_time_adds_up_and_any_sign_of_life_resets_it() -> None:
    dog = Watchdog(limit_s=60, every_s=20)
    assert [dog.look() for _ in range(3)] == [False, False, False]
    dog.beat()
    assert [dog.look() for _ in range(3)] == [False, False, False]
    assert dog.look() is True


def test_a_long_command_gets_its_own_time_limit_on_top() -> None:
    dog = Watchdog(limit_s=60, every_s=20)
    with dog.during(120):
        assert [dog.look() for _ in range(9)] == [False] * 9
        assert dog.look() is True
    assert [dog.look() for _ in range(3)] == [False] * 3  # the end is a sign of life


def test_a_deploy_step_may_be_quiet_for_longer_than_an_idle_pass(tmp_path: Path) -> None:
    h = make_harness(tmp_path)
    dog = h.parts.watchdog = Watchdog(every_s=60)
    agent = h.agent()
    agent.write_state()
    assert dog.limit_s == wd.IDLE_LIMIT_S == 15 * 60
    agent._on_phase("building", "d1", None)
    assert dog.limit_s == wd.DEPLOY_LIMIT_S > wd.IDLE_LIMIT_S
    agent._on_phase("idle", None, None)
    assert dog.limit_s == wd.IDLE_LIMIT_S


def test_the_loop_runs_under_the_watchdog(tmp_path: Path, monkeypatch) -> None:
    h = make_harness(tmp_path)
    agent = h.agent()
    seen: list[str] = []
    monkeypatch.setattr(h.parts.watchdog, "start", lambda: seen.append("start"))
    monkeypatch.setattr(h.parts.watchdog, "stop", lambda: seen.append("stop"))

    def tick() -> None:
        seen.append("tick")
        agent.exit_code = 3

    monkeypatch.setattr(agent, "tick", tick)
    assert agent.run_forever() == 3
    assert seen == ["start", "tick", "stop"]


def test_sleeps_commands_and_requests_are_signs_of_life(tmp_path: Path) -> None:
    h = make_harness(tmp_path)
    machine = Machine(clock=FakeClock(), shell=FakeShell(), probe=FakeProbe())
    parts = build_parts(h.home, h.settings, machine=machine, http=FakeHttp())
    dog = parts.watchdog
    dog.every_s = dog.limit_s

    def one_look_left(act) -> bool:
        dog.beat()
        assert dog.look() is False
        act()
        return dog.look() is False

    assert one_look_left(lambda: parts.machine.clock.sleep(1))
    assert one_look_left(lambda: parts.machine.shell.run(["git"], timeout=5))
    assert one_look_left(lambda: parts.app.health())
    assert not one_look_left(lambda: None)
    # The collaborators got the watched ones too.
    assert parts.mirror.shell is parts.machine.shell


_HANGS = """
import subprocess, sys, time
from pathlib import Path
from stonks.autodeploy.watchdog import Watchdog
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
Path(sys.argv[1]).write_text(str(child.pid))
dog = Watchdog(limit_s=0.5, every_s=0.1)
dog.start()
time.sleep(60)
"""


def test_a_hung_deployer_exits_with_its_own_code_and_leaves_nothing(tmp_path: Path) -> None:
    script = tmp_path / "hangs.py"
    script.write_text(_HANGS, encoding="utf-8")
    started = time.monotonic()
    done = subprocess.run(
        [sys.executable, str(script), str(tmp_path / "pid")],
        capture_output=True,
        text=True,
        timeout=55,
        creationflags=HIDDEN,
        check=False,
    )
    assert time.monotonic() - started < 45
    assert done.returncode == HUNG_EXIT_CODE
    assert "no sign of life" in done.stderr
    probe, pid = RealSystemProbe(), int((tmp_path / "pid").read_text())
    for _ in range(50):
        if not probe.pid_alive(pid):
            return
        time.sleep(0.1)
    pytest.fail("the child of the hung deployer still runs")
