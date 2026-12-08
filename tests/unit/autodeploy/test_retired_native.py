"""The native launcher stays retired after the move to Compose (containers
plan fix 1, REQ-OPS-CD-66): ``run-app.ps1`` starts nothing while
``control/retired-native`` exists or ``deploy.toml`` says
``runner = "compose"``, and it leaves ``launcher.json`` to the Compose
runner."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from stonks.autodeploy.contract import NATIVE_REFUSED_FILE, RETIRED_NATIVE_FILE
from stonks.autodeploy.settings import DeploySettings

ROOT = Path(__file__).resolve().parents[3]
RUN_APP = ROOT / "deploy" / "pc" / "run-app.ps1"


def test_launcher_checks_the_marker_before_every_start() -> None:
    text = RUN_APP.read_text(encoding="utf-8")
    assert "'retired-native'" in text and "native-refused.txt" in text
    assert RETIRED_NATIVE_FILE == "control/retired-native"
    assert NATIVE_REFUSED_FILE == "control/native-refused.txt"
    # Once before the loop, and again after every wait, right before db init.
    first = text.index("Exit-IfRetired\n") if "Exit-IfRetired\n" in text else -1
    assert first != -1
    body = text[text.index("while ($true)") :]
    assert body.index("Exit-IfRetired") < body.index("& $exe db init")


def test_example_settings_keep_the_task_runner() -> None:
    data = tomllib.loads((ROOT / "deploy" / "pc" / "deploy.example.toml").read_text("utf-8"))
    settings = DeploySettings(**data["deploy"])
    assert settings.runner == "task"
    assert settings.compose_stop_seconds == 720
    assert settings.wsl_distro == "stonks"


def _run(home: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(RUN_APP),
            "-DeployHome",
            str(home),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        creationflags=0x08000000,  # CREATE_NO_WINDOW
        check=False,
    )


windows_only = pytest.mark.skipif(
    sys.platform != "win32" or shutil.which("powershell") is None, reason="Windows PowerShell"
)


@windows_only
def test_marker_stops_the_launcher_before_anything_starts(tmp_path: Path) -> None:
    home = tmp_path / "deploy home"
    marker = home / RETIRED_NATIVE_FILE
    marker.parent.mkdir(parents=True)
    marker.write_text("moved to Compose 2026-12-19", encoding="utf-8")
    # A pointer the launcher would otherwise start at once.
    (home / "current.json").write_text('{"sha": "abc", "path": "C:/nowhere"}', encoding="utf-8")
    done = _run(home)
    assert done.returncode == 0, done.stdout + done.stderr
    refused = (home / NATIVE_REFUSED_FILE).read_text(encoding="utf-8")
    assert "retired-native" in refused
    assert not (home / "control" / "launcher.json").exists()


@windows_only
def test_compose_runner_setting_stops_the_launcher(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "deploy.toml").write_text(
        '[deploy]\n# runner = "task" was the old way\nrunner = "compose"\n', encoding="utf-8"
    )
    done = _run(home)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "runner" in (home / NATIVE_REFUSED_FILE).read_text(encoding="utf-8")
    assert not (home / "control" / "launcher.json").exists()
