"""Run the PowerShell launchers of ``deploy/pc`` for real, hidden, against
fake programs in temp folders. A fake program is a small Python script
behind the exact path the launcher starts (``.venv\\Scripts\\python.exe``,
``.venv\\Scripts\\stonks.exe``). Nothing touches a real deploy home."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

import pytest

PC = Path(__file__).resolve().parents[3] / "deploy" / "pc"
#: Windows PowerShell 5.1 is what the scheduled tasks run.
SHELL = shutil.which("powershell") or shutil.which("pwsh")
HIDDEN = 0x08000000 if sys.platform == "win32" else 0

needs_powershell = pytest.mark.skipif(SHELL is None, reason="no PowerShell on this machine")

_STUB = """
using System; using System.Diagnostics; using System.IO; using System.Text;
public static class Stub {
  public static int Main(string[] args) {
    string self = Process.GetCurrentProcess().MainModule.FileName;
    StringBuilder line = new StringBuilder("\\"" + self + ".py\\"");
    foreach (string a in args) { line.Append(" \\"" + a + "\\""); }
    ProcessStartInfo info = new ProcessStartInfo(@"PYTHON", line.ToString());
    info.UseShellExecute = false;
    using (Process p = Process.Start(info)) { p.WaitForExit(); return p.ExitCode; }
  }
}
"""


@lru_cache(maxsize=1)
def _stub_exe() -> Path:
    """A console program that runs ``<itself>.py`` with this Python."""
    folder = Path(tempfile.mkdtemp(prefix="stonks-stub-"))
    source, exe = folder / "stub.cs", folder / "stub.exe"
    source.write_text(_STUB.replace("PYTHON", sys.executable), encoding="utf-8")
    command = (
        f"Add-Type -Path '{source}' -OutputAssembly '{exe}' -OutputType ConsoleApplication"
        " -ErrorAction Stop"
    )
    powershell = shutil.which("powershell")
    assert powershell is not None
    done = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        timeout=120,
        creationflags=HIDDEN,
        check=False,
    )
    assert done.returncode == 0 and exe.is_file(), done.stdout + done.stderr
    return exe


def fake_program(path: Path, script: str) -> None:
    """Put a program at ``path`` (a ``.exe`` name) that runs ``script``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    body = path.with_name(path.name + ".py")
    body.write_text(script, encoding="utf-8")
    if sys.platform == "win32":
        shutil.copyfile(_stub_exe(), path)
    else:
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{body}" "$@"\n', encoding="utf-8")
        path.chmod(0o755)


def start_launcher(
    script: Path, home: Path, *, prelude: str = "", log: Path
) -> subprocess.Popen[bytes]:
    """Start ``script`` with ``-DeployHome home``. ``prelude`` runs first in
    the same session: a function in it stands in for a cmdlet."""
    assert SHELL is not None
    wrapper = log.with_suffix(".ps1")
    wrapper.write_text(
        f"{prelude}\n& '{script}' -DeployHome '{home}'\nexit $LASTEXITCODE\n", encoding="utf-8"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("STONKS_")}
    with log.open("wb") as out:
        return subprocess.Popen(
            [SHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"]
            + ["-File", str(wrapper)],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            creationflags=HIDDEN,
            env=env,
        )


def stop_launcher(proc: subprocess.Popen[bytes]) -> None:
    """End a launcher a failed test left running, with its children."""
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True,
            creationflags=HIDDEN,
            check=False,
        )
    else:
        proc.kill()
    proc.wait(timeout=30)
