"""After the cutover the app runs from its release folder, whatever happens
in the dev checkout (REQ-OPS-CD-40).

A real ``git`` repository stands in for GitHub and for the dev checkout, the
real ``ReleaseBuilder`` makes the release, and the real ``run-app.ps1``
starts it, hidden, from a temp deploy home. ``uv sync`` is faked: it puts a
small program at ``.venv\\Scripts\\stonks.exe`` of the folder it runs in.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

import pytest

from stonks.autodeploy.contract import CURRENT_POINTER, LAUNCHER_FILE, LauncherStatus
from stonks.autodeploy.files import read_model, write_json
from stonks.autodeploy.pipeline import write_app_env
from stonks.autodeploy.release import Mirror, ReleaseBuilder
from stonks.autodeploy.system import RunResult
from tests.unit.autodeploy.harness import make_harness
from tests.unit.autodeploy.launchers import (
    PC,
    fake_program,
    needs_powershell,
    start_launcher,
    stop_launcher,
)

from .test_local_repo_deploy import GitThenFakes, _commit, _git

pytestmark = [
    pytest.mark.slow,
    needs_powershell,
    pytest.mark.skipif(shutil.which("git") is None, reason="needs git"),
]

#: The app: notes which code it runs, waits to be told, notes it again (the
#: process that kept running) and asks for a restart the first time.
_APP = """
import json, os, sys, time
from pathlib import Path
root = Path(sys.argv[0]).resolve().parents[2]
home = Path(os.environ["STONKS_DEPLOY_HOME"])
def note(what):
    row = {"what": what, "code": (root / "src/stonks/app/x.py").read_text(), "root": str(root),
           "cwd": str(Path.cwd()), "sha": os.environ["STONKS_RELEASE_SHA"],
           "dir": os.environ["STONKS_RELEASE_DIR"]}
    with (home / "app-runs.jsonl").open("a") as out:
        out.write(json.dumps(row) + "\\n")
if sys.argv[1:] == ["db", "init"]:
    sys.exit(0)
assert sys.argv[1] == "serve"
again = (home / "go-on").exists()
note("restarted" if again else "started")
if again:
    sys.exit(0)
deadline = time.monotonic() + 60
while not (home / "go-on").exists() and time.monotonic() < deadline:
    time.sleep(0.1)
note("still running")
sys.exit(75)
"""


class FakeUv(GitThenFakes):
    def __init__(self) -> None:
        super().__init__()
        self.syncs: list[dict[str, Any]] = []

    def run(self, args, **kwargs) -> RunResult:
        if args[0] == "uv":
            self.syncs.append(kwargs)
            fake_program(Path(kwargs["cwd"]) / ".venv" / "Scripts" / "stonks.exe", _APP)
        return super().run(args, **kwargs)


def _rows(home: Path) -> list[dict[str, str]]:
    path = home / "app-runs.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def _wait(condition, proc, log: Path, seconds: float = 90) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        if proc.poll() is not None or time.monotonic() > deadline:
            raise AssertionError(log.read_text(encoding="utf-8", errors="replace"))
        time.sleep(0.1)


def test_the_dev_checkout_never_reaches_the_running_app(tmp_path: Path, monkeypatch) -> None:
    origin, checkout = tmp_path / "origin.git", tmp_path / "checkout"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(checkout))
    _git(checkout, "symbolic-ref", "HEAD", "refs/heads/main")
    v1 = _commit(checkout, {"src/stonks/app/x.py": "v1"}, "Release one (#1)")

    # The deployer may be started from a shell of the dev checkout: its
    # environment must not steer the build there.
    monkeypatch.setenv("VIRTUAL_ENV", str(checkout / ".venv"))
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(checkout / ".venv"))
    h = make_harness(tmp_path)
    uv = FakeUv()
    mirror = Mirror(uv, h.home / "mirror.git", str(origin), "main")
    mirror.fetch()
    builder = ReleaseBuilder(
        home=h.home, mirror=mirror, shell=uv, clock=h.clock, heavy_lock_path=tmp_path / "lock"
    )
    release = builder.pointer(builder.build(v1))
    [sync] = uv.syncs
    assert Path(sync["cwd"]) == Path(release.path)
    assert not {"VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"} & sync["env"].keys()
    folder = Path(release.path).resolve()
    assert h.home.resolve() in folder.parents and checkout.resolve() not in folder.parents

    write_json(h.home / CURRENT_POINTER, release)
    (h.home / LAUNCHER_FILE).unlink()
    (tmp_path / "data").mkdir()
    write_app_env(h.home, h.settings)
    log = tmp_path / "launcher.log"
    proc = start_launcher(PC / "run-app.ps1", h.home, log=log)
    try:
        _wait(lambda: len(_rows(h.home)) == 1, proc, log)
        # Agents work in the dev checkout: an edit, a merge, a branch switch
        # and an environment sync, all while the app runs.
        (checkout / "src/stonks/app/x.py").write_text("edited", encoding="utf-8")
        fake_program(checkout / ".venv" / "Scripts" / "stonks.exe", "raise SystemExit(9)")
        _git(checkout, "switch", "-q", "-c", "work")
        _git(checkout, "commit", "-q", "-am", "Work in progress")
        _git(checkout, "push", "-q", "origin", "HEAD:main")
        mirror.fetch()
        (h.home / "go-on").write_text("", encoding="utf-8")
        assert proc.wait(timeout=90) == 0, log.read_text(encoding="utf-8", errors="replace")
    finally:
        stop_launcher(proc)

    rows = _rows(h.home)
    assert [r["what"] for r in rows] == ["started", "still running", "restarted"]
    for row in rows:
        assert row["code"] == "v1" and row["sha"] == v1
        assert Path(row["root"]).resolve() == folder
        assert Path(row["cwd"]).resolve() == folder and Path(row["dir"]).resolve() == folder
    status = read_model(h.home / LAUNCHER_FILE, LauncherStatus)
    assert status is not None and status.sha == v1 and status.start_count == 2
