"""Deploy, gate failure and rollback against a local bare repository
(docs/design/auto-deploy.md section 13, lane A integration).

Real ``git`` on a scratch repository stands in for GitHub; ``uv`` and
``npm`` are faked, and so are the app, its launcher and the task runner.
Nothing reaches the network, the real app or the Task Scheduler.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from stonks.autodeploy.contract import RELEASE_INFO_FILE
from stonks.autodeploy.pipeline import DeployRequest, Done
from stonks.autodeploy.release import Mirror, ReleaseBuilder
from stonks.autodeploy.system import RunResult, SubprocessShell
from tests.unit.autodeploy.fakes import ReleaseBehaviour
from tests.unit.autodeploy.harness import make_harness

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(shutil.which("git") is None, reason="needs git"),
]


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        creationflags=0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
    )
    return done.stdout.strip()


def _commit(work: Path, files: dict[str, str], message: str) -> str:
    for name, text in files.items():
        path = work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", message)
    _git(work, "push", "-q", "origin", "HEAD:main")
    return _git(work, "rev-parse", "HEAD")


class GitThenFakes(SubprocessShell):
    """Real git; uv and npm answer success without running."""

    def run(self, args, **kwargs) -> RunResult:
        if args and args[0] == "git":
            return super().run(args, **kwargs)
        return RunResult(0, "", "")


def test_deploy_then_failed_release_rolls_back(tmp_path: Path) -> None:
    """REQ-OPS-CD-4, CD-6, CD-15, CD-21, CD-25 with a real mirror."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    _git(work, "symbolic-ref", "HEAD", "refs/heads/main")
    _commit(
        work,
        {
            "README.md": "v0",
            "src/stonks/store/migrations_sqlite/001_init.sql": "",
            # The running release's stores hold lake 001 too: a release
            # without it would be a schema downgrade (review finding 6).
            "src/stonks/store/migrations_duckdb/001_init.sql": "",
        },
        "Start (#1)",
    )
    v1 = _commit(work, {"src/stonks/app/x.py": "v1"}, "Release one (#2)")

    h = make_harness(tmp_path)
    shell = GitThenFakes()
    mirror = Mirror(shell, h.home / "mirror.git", str(origin), "main")
    mirror.fetch()
    builder = ReleaseBuilder(
        home=h.home,
        mirror=mirror,
        shell=shell,
        clock=h.clock,
        heavy_lock_path=tmp_path / "heavy.lock",
    )
    h.pipeline.mirror = mirror
    h.pipeline.builder = builder

    first = h.pipeline.deploy(DeployRequest(sha=v1))
    assert isinstance(first, Done) and first.record.result == "deployed"
    assert first.record.pr == 2 and first.record.title == "Release one"
    release = h.home / "releases" / v1
    assert (release / "src" / "stonks" / "app" / "x.py").read_text(encoding="utf-8") == "v1"
    assert (release / RELEASE_INFO_FILE).is_file()
    assert not (release / ".git").exists()

    # A docs-only change is no runtime change against the running release.
    v2 = _commit(work, {"docs/guide.md": "words"}, "Docs (#3)")
    mirror.fetch()
    from stonks.autodeploy.planner import is_runtime_change

    assert not is_runtime_change(mirror.changed_paths(v1, v2) or ["x"])

    # A release that crashes at start is rolled back to v1.
    v3 = _commit(work, {"src/stonks/app/x.py": "v3"}, "Release three (#4)")
    mirror.fetch()
    assert mirror.between(v1, v3) == [v3, v2]
    h.app.behaviours[v3] = ReleaseBehaviour(mode="crash")
    second = h.pipeline.deploy(DeployRequest(sha=v3))
    assert isinstance(second, Done) and second.record.result == "rolled_back"
    assert h.current().sha == v1 and h.app.up
    results = [r.result for r in reversed(h.history.recent(10))]
    assert results == ["deployed", "rolled_back"]
    assert h.runner.force_stops == []
