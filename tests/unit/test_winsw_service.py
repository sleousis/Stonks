"""The home PC's Windows service under WinSW (REQ-OPS-DEP-26).

The XML is checked for the owner's rules (starts at boot, hidden, restarts
without a limit, logs rolled, no stored password, stop through the drain).
The PowerShell host and stop scripts run for real against fake launchers
and a fake app on loopback; they skip where no PowerShell is installed.
"""

from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

WINSW = Path(__file__).parents[2] / "deploy" / "pc" / "winsw"
SHELL = shutil.which("pwsh") or shutil.which("powershell")
needs_powershell = pytest.mark.skipif(SHELL is None, reason="no PowerShell on this machine")


def _xml() -> ET.Element:
    return ET.parse(WINSW / "StonksApp.xml").getroot()


def test_the_service_starts_at_boot_hidden():
    root = _xml()
    assert root.findtext("id") == "StonksApp"
    assert root.findtext("startmode") == "Automatic"
    assert root.find("interactive") is None  # session 0: no window
    assert root.find("serviceaccount") is None  # the installer asks; no password on disk
    assert "service-host.ps1" in (root.findtext("arguments") or "")
    assert (root.findtext("executable") or "").lower().endswith("powershell.exe")


def test_every_crash_restarts_it():
    root = _xml()
    actions = root.findall("onfailure")
    assert actions and {a.get("action") for a in actions} == {"restart"}
    # Windows repeats the last action for every later failure: no limit.
    assert root.findtext("resetfailure") == "1 hour"


def test_a_stop_goes_through_the_drain():
    root = _xml()
    assert "stop-app.ps1" in (root.findtext("stoparguments") or "")
    assert root.findtext("stopexecutable")


def test_the_wrapper_logs_roll():
    log = _xml().find("log")
    assert log is not None and log.get("mode") == "roll-by-size"
    assert int(log.findtext("keepFiles") or 0) >= 1
    assert int(log.findtext("sizeThreshold") or 0) > 0


def test_the_installer_pins_winsw_and_needs_admin_once():
    text = (WINSW / "install-service.ps1").read_text(encoding="utf-8")
    assert text.startswith("#Requires -RunAsAdministrator")
    assert re.search(r"\$WinswSha256 = '[0-9A-F]{64}'", text)
    assert "install /p" in text  # Windows keeps the account's password
    assert "Disable-ScheduledTask" in text
    uninstall = (WINSW / "uninstall-service.ps1").read_text(encoding="utf-8")
    assert "Enable-ScheduledTask" in uninstall
    assert "-Recurse" not in text + uninstall


# ---- the scripts, run for real --------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _service(tmp_path: Path, *, port: int, launcher: str = "exit 0", **extra) -> Path:
    service = tmp_path / "service"
    service.mkdir()
    for name in ("common.ps1", "service-host.ps1", "stop-app.ps1"):
        shutil.copy(WINSW / name, service / name)
    fallback = tmp_path / "run-app.ps1"
    fallback.write_text(launcher + "\n", encoding="utf-8")
    config = {
        "deploy_home": str(tmp_path / "deploy"),
        "fallback_launcher": str(fallback),
        "env_file": str(tmp_path / ".env"),
        "app_log": str(tmp_path / "app.log"),
        "port": port,
        "extra_path": [],
        "drain_retry_seconds": 1,
        **extra,
    }
    (service / "service.json").write_text(json.dumps(config), encoding="utf-8")
    return service


def _run(script: Path, timeout: float = 60) -> subprocess.CompletedProcess[str]:
    assert SHELL is not None
    return subprocess.run(
        [
            SHELL,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


@needs_powershell
def test_a_crashing_fallback_launcher_fails_the_service(tmp_path):
    service = _service(tmp_path, port=_free_port(), launcher="exit 3")
    assert _run(service / "service-host.ps1").returncode == 3


@needs_powershell
def test_a_fallback_app_that_ends_by_itself_is_restarted(tmp_path):
    # data\run-app.ps1 has no loop: its end without a stop is a failure.
    service = _service(tmp_path, port=_free_port(), launcher="exit 0")
    assert _run(service / "service-host.ps1").returncode == 1


@needs_powershell
def test_the_host_runs_the_release_the_deployer_marks_current(tmp_path):
    service = _service(tmp_path, port=_free_port(), launcher="exit 9")
    home = tmp_path / "deploy"
    (home / "bin").mkdir(parents=True)
    (home / "current.json").write_text('{"sha": "abc"}', encoding="utf-8")
    seen = tmp_path / "seen.txt"
    (home / "bin" / "run-app.ps1").write_text(
        "param([string]$DeployHome)\n"
        f"Set-Content -LiteralPath '{seen}' -Value $DeployHome\n"
        "exit 0\n",
        encoding="utf-8",
    )
    result = _run(service / "service-host.ps1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert seen.read_text(encoding="utf-8").strip() == str(home)


@needs_powershell
def test_after_a_drained_stop_the_host_ends_the_launcher_and_exits_clean(tmp_path):
    started = tmp_path / "launcher-started"
    service = _service(
        tmp_path,
        port=_free_port(),
        launcher=f"Set-Content -LiteralPath '{started}' -Value up; while ($true) {{ Start-Sleep 1 }}",
    )
    hold = tmp_path / "deploy" / "control" / "hold"
    hold.parent.mkdir(parents=True)
    host = subprocess.Popen(
        [
            SHELL or "",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(service / "service-host.ps1"),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        # The stop script marks the stop and holds the launcher; the app's
        # port is already free (it exited after the drain). Wait until the
        # launcher runs: the host clears both files when it starts, and a
        # slow PowerShell start on a busy CI runner used to clear them after
        # the test wrote them, so the host never stopped.
        deadline = time.monotonic() + 45
        while not started.exists():
            assert host.poll() is None and time.monotonic() < deadline
            time.sleep(0.2)
        hold.write_text("winsw-stop", encoding="utf-8")
        (service / "stopping").write_text("now", encoding="utf-8")
        assert host.wait(timeout=60) == 0
    finally:
        if host.poll() is None:
            host.kill()
    assert not hold.exists()
    assert not (service / "stopping").exists()


@needs_powershell
def test_the_host_rolls_a_big_app_log(tmp_path):
    service = _service(tmp_path, port=_free_port(), launcher="exit 3", app_log_max_mb=0.0001)
    (tmp_path / "app.log").write_text("x" * 2000, encoding="utf-8")
    _run(service / "service-host.ps1")
    assert (tmp_path / "app.log.1").read_text(encoding="utf-8") == "x" * 2000


class _FakeApp:
    """The app's drain API on loopback: refuses once, drains, exits."""

    def __init__(self, *, has_drain: bool = True) -> None:
        self.calls: list[tuple[str, str, str | None]] = []
        self.polls = 0
        self.refused = False
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def _answer(self, status: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                fake.calls.append(("POST", self.path, self.headers.get("Authorization")))
                if not has_drain:
                    self._answer(404, {"detail": "Not Found"})
                    fake.close_soon()
                elif self.path == "/api/ops/drain" and not fake.refused:
                    fake.refused = True
                    self._answer(409, {"detail": "a tick is running"})
                elif self.path == "/api/ops/drain":
                    self._answer(202, {"state": "draining"})
                elif self.path == "/api/ops/drain/exit":
                    self._answer(202, {"state": "exiting"})
                    fake.close_soon()

            def do_GET(self) -> None:
                fake.calls.append(("GET", self.path, self.headers.get("Authorization")))
                fake.polls += 1
                self._answer(200, {"state": "drained" if fake.polls >= 2 else "draining"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close_soon(self) -> None:
        def close() -> None:
            self.server.shutdown()
            self.server.server_close()

        threading.Thread(target=close, daemon=True).start()


@needs_powershell
def test_stop_drains_then_asks_the_app_to_exit(tmp_path):
    app = _FakeApp()
    service = _service(tmp_path, port=app.port)
    (tmp_path / ".env").write_text("STONKS_DEPLOY_TOKEN=tok-123\n", encoding="utf-8")
    result = _run(service / "stop-app.ps1")
    assert result.returncode == 0, result.stdout + result.stderr
    paths = [(m, p) for m, p, _ in app.calls]
    assert paths[0] == ("POST", "/api/ops/drain")  # refused: a tick runs
    assert paths[1] == ("POST", "/api/ops/drain")  # asked again
    assert paths[-1] == ("POST", "/api/ops/drain/exit")
    assert ("GET", "/api/ops/drain") in paths
    assert {auth for _, _, auth in app.calls} == {"Bearer tok-123"}
    assert "tok-123" not in result.stdout + result.stderr
    assert (service / "stopping").exists()
    hold = tmp_path / "deploy" / "control" / "hold"
    assert hold.read_text(encoding="utf-8").strip() == "winsw-stop"


@needs_powershell
@pytest.mark.skipif(
    sys.platform == "win32",
    reason="on Windows the stop ends the process that owns the app's port with "
    "taskkill, and the fake app is served by this test process",
)
def test_stop_of_an_app_without_the_drain_api_ends(tmp_path):
    app = _FakeApp(has_drain=False)
    service = _service(tmp_path, port=app.port)
    result = _run(service / "stop-app.ps1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "no drain API" in result.stdout


@needs_powershell
def test_stop_when_the_app_is_not_running(tmp_path):
    service = _service(tmp_path, port=_free_port())
    result = _run(service / "stop-app.ps1")
    assert result.returncode == 0
    assert "not running" in result.stdout
