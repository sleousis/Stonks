"""``deploy/pc/run-app.ps1`` leaves a retired data folder alone (REQ-OPS-DEP-28)."""

from __future__ import annotations

import json
import time
from pathlib import Path

from .launchers import PC, fake_program, needs_powershell, start_launcher, stop_launcher

SHA = "a" * 40


def _wait_for(path: Path, text: str, seconds: float = 60) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if text in path.read_text(encoding="utf-8"):
                return
        except OSError:
            pass
        time.sleep(0.1)
    raise AssertionError(f"{text!r} never came in {path}")


@needs_powershell
def test_the_launcher_waits_while_the_data_folder_is_retired(tmp_path: Path) -> None:
    home, release = tmp_path / "home", tmp_path / "release"
    data = tmp_path / "data" / "eodhd"
    for folder in (home / "bin", data, tmp_path / "data" / "control"):
        folder.mkdir(parents=True)
    calls = tmp_path / "calls.txt"
    fake_program(
        release / ".venv" / "Scripts" / "stonks.exe",
        f"import sys\nopen({str(calls)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n",
    )
    (home / "current.json").write_text(
        json.dumps({"sha": SHA, "path": str(release)}), encoding="utf-8"
    )
    (home / "bin" / "app-env.json").write_text(
        json.dumps(
            {
                "env_file": str(tmp_path / "none.env"),
                "env_keys": [],
                "env": {"STONKS_DATA_DIR": str(data)},
                "log": str(tmp_path / "app.log"),
                "host": "127.0.0.1",
                "port": 1,
            }
        ),
        encoding="utf-8",
    )
    marker = tmp_path / "data" / "control" / "retired-native"
    marker.touch()
    prelude = "function Start-Sleep { Microsoft.PowerShell.Utility\\Start-Sleep -Milliseconds 100 }"
    proc = start_launcher(PC / "run-app.ps1", home, prelude=prelude, log=tmp_path / "out.log")
    try:
        _wait_for(home / "control" / "launcher.json", "waiting_stop")
        time.sleep(0.5)
        assert not calls.exists()
        marker.unlink()
        assert proc.wait(timeout=60) == 0
    finally:
        stop_launcher(proc)
    assert calls.read_text(encoding="utf-8").splitlines()[0] == "db init"
