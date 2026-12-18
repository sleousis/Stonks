"""``deploy/scripts/ibkr-login.sh`` types a login into the gateway's secret
files and never shows it (REQ-EXEC-CONN-10)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "deploy" / "scripts" / "ibkr-login.sh"
GIT_BASH = Path("C:/Program Files/Git/bin/bash.exe")
BASH = str(GIT_BASH) if GIT_BASH.exists() else shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")


def run(tmp_path: Path, *args: str, typed: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(BASH), SCRIPT.as_posix(), *args],
        input=typed.encode(),
        capture_output=True,
        env={**os.environ, "STONKS_IBKR_SECRETS_DIR": tmp_path.as_posix()},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )  # type: ignore[return-value]


def test_it_writes_the_files_compose_mounts_and_prints_no_secret(tmp_path):
    done = run(tmp_path, "2", "paper", typed="someuser\nhunter2 x\n")
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "2_paper_username.txt").read_bytes() == b"someuser"
    assert (tmp_path / "2_paper_password.txt").read_bytes() == b"hunter2 x"
    said = done.stdout + done.stderr
    assert b"hunter2" not in said and b"someuser" not in said
    assert b"ib-gateway-2-paper" in said


def test_clear_empties_both_files(tmp_path):
    run(tmp_path, "2", "live", typed="u\np\n")
    assert run(tmp_path, "2", "live", "--clear").returncode == 0
    assert [f.read_bytes() for f in sorted(tmp_path.iterdir())] == [b"", b""]


@pytest.mark.parametrize("args", [("../x", "paper"), ("2", "demo"), ("2", "paper", "--other"), ()])
def test_it_refuses_anything_else_and_writes_nothing(tmp_path, args):
    assert run(tmp_path, *args, typed="u\np\n").returncode != 0
    assert list(tmp_path.iterdir()) == []


def test_an_empty_password_writes_nothing(tmp_path):
    assert run(tmp_path, "2", "paper", typed="u\n\n").returncode == 1
    assert list(tmp_path.iterdir()) == []
