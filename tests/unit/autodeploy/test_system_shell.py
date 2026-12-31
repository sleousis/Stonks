"""The deployer's real shell: a time limit holds for the whole process tree,
so no hung program can stop the deployer (REQ-OPS-CD-33)."""

from __future__ import annotations

import shutil
import socket
import sys
import time
from pathlib import Path

import pytest

from stonks.autodeploy.system import RealSystemProbe, SubprocessShell

#: Python itself, not the launcher a virtual environment puts before it, so
#: the parents below are exactly the ones the test names.
_PYTHON = getattr(sys, "_base_executable", sys.executable)

#: The grandchild lives this long, far past every limit below.
_LIVES = 40

_CHILD = "import sys, time; print('working', flush=True); time.sleep({lives})"

#: A launcher, as ``npm.cmd`` and ``stonks.exe`` are: the real program is its
#: child and shares its output.
_LAUNCHER = """
import subprocess, sys
from pathlib import Path
child = subprocess.Popen([sys.executable, "-c", {child!r}])
Path(sys.argv[1]).write_text(str(child.pid))
{then}
"""


def _launcher(tmp_path: Path, then: str) -> list[str]:
    script = tmp_path / "launcher.py"
    script.write_text(
        _LAUNCHER.format(child=_CHILD.format(lives=_LIVES), then=then), encoding="utf-8"
    )
    return [_PYTHON, str(script), str(tmp_path / "child.pid")]


def _gone(pid: int, within: float = 10) -> bool:
    probe = RealSystemProbe()
    end = time.monotonic() + within
    while time.monotonic() < end:
        if not probe.pid_alive(pid):
            return True
        time.sleep(0.1)
    return False


@pytest.mark.parametrize("then", ["child.wait()", "sys.exit(0)"], ids=["waits", "left"])
def test_a_timeout_ends_the_program_and_everything_it_started(tmp_path: Path, then: str) -> None:
    """Also when the launcher itself has gone and only its child holds on."""
    started = time.monotonic()
    result = SubprocessShell().run(_launcher(tmp_path, then), timeout=3)
    assert time.monotonic() - started < 25
    assert result.code == 124 and "timed out after 3 s" in result.stderr
    assert "working" in result.stdout  # what it said before is kept
    assert _gone(int((tmp_path / "child.pid").read_text()))


@pytest.mark.skipif(shutil.which("git") is None, reason="no git on this machine")
def test_git_against_a_silent_server_comes_back(tmp_path: Path) -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        url = f"http://127.0.0.1:{server.getsockname()[1]}/x.git"
        started = time.monotonic()
        result = SubprocessShell().run(["git", "ls-remote", url, "refs/heads/main"], timeout=3)
        assert time.monotonic() - started < 25
    assert not result.ok


def test_git_gives_up_on_a_dead_transfer_and_never_asks_a_question(monkeypatch) -> None:
    show = [
        sys.executable,
        "-c",
        "import os, sys; print(os.environ.get('GIT_HTTP_LOW_SPEED_LIMIT'),"
        " os.environ.get('GIT_HTTP_LOW_SPEED_TIME'), os.environ.get('GIT_TERMINAL_PROMPT'),"
        " repr(sys.stdin.read()))",
    ]
    monkeypatch.delenv("GIT_HTTP_LOW_SPEED_TIME", raising=False)
    assert SubprocessShell().run(show, timeout=30).stdout.split() == ["1", "30", "0", "''"]
    # A value somebody set stays.
    monkeypatch.setenv("GIT_HTTP_LOW_SPEED_TIME", "90")
    assert SubprocessShell().run(show, timeout=30).stdout.split()[1] == "90"


def test_a_normal_run_reports_its_output_and_code() -> None:
    code = "import sys; print('out'); print('err', file=sys.stderr); sys.exit(7)"
    result = SubprocessShell().run([sys.executable, "-c", code], timeout=30)
    assert (result.code, result.stdout.strip(), result.stderr.strip()) == (7, "out", "err")
    assert SubprocessShell().run(["no-such-program-here"], timeout=30).code == 127
