"""Release folders, the rehearsal, the guards and the self-update
(REQ-OPS-CD-12 to CD-17, CD-35)."""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from stonks.autodeploy.contract import REHEARSAL_ENV, RELEASE_INFO_FILE, ReleaseInfo, ReleasePointer
from stonks.autodeploy.files import read_model, write_json
from stonks.autodeploy.guards import HeavyLockTimeout, heavy_lock, resource_blockers
from stonks.autodeploy.http import HttpUnavailable
from stonks.autodeploy.rehearsal import Rehearsal, latest_state_backup
from stonks.autodeploy.release import BuildFailed, Mirror, ReleaseBuilder, migrations_in
from stonks.autodeploy.selfupdate import SelfUpdate, deployer_changed, installer_changed
from stonks.autodeploy.system import RunResult

from .fakes import T0, FakeClock, FakeHttp, FakeProbe, FakeProc, FakeShell, json_response, make_zip

SHA = "f" * 40
FILES = {
    "pyproject.toml": "[project]\nname='stonks'\n",
    "src/stonks/store/migrations_sqlite/001_init.sql": "",
    "src/stonks/store/migrations_sqlite/067_open_signup.sql": "",
    "src/stonks/store/migrations_duckdb/001_init.sql": "",
    "web/package.json": "{}",
}


def _git_shell(tmp_path: Path, *, uv_ok: bool = True, npm_ok: bool = True) -> FakeShell:
    shell = FakeShell()

    def archive(args, **_):
        make_zip(Path(args[args.index("-o") + 1]), FILES)
        return RunResult(0)

    def npm_build(args, cwd=None, **_):
        (Path(cwd) / "dist").mkdir(exist_ok=True)
        (Path(cwd) / "node_modules").mkdir(exist_ok=True)
        return RunResult(0)

    shell.on(lambda a: "archive" in a, archive)
    shell.on(
        lambda a: "log" in a, RunResult(0, "Add the drain (#112)\x002026-12-06T11:58:00+00:00\n")
    )
    shell.on(
        lambda a: a[:2] == ["uv", "sync"],
        RunResult(0 if uv_ok else 1, "", "" if uv_ok else "no network"),
    )
    shell.on(
        lambda a: a[1:3] == ["run", "build"],
        npm_build if npm_ok else RunResult(1, "", "ng build failed"),
    )
    return shell


def _builder(tmp_path: Path, shell: FakeShell) -> ReleaseBuilder:
    home = tmp_path / "home"
    mirror = Mirror(shell, home / "mirror.git", "https://example.invalid/r.git")
    return ReleaseBuilder(
        home=home,
        mirror=mirror,
        shell=shell,
        clock=FakeClock(),
        heavy_lock_path=tmp_path / "heavy.lock",
        npm="npm",
    )


def test_build_makes_a_complete_release_folder(tmp_path: Path) -> None:
    """REQ-OPS-CD-13, CD-15: source, locked env, console; heavy steps low priority."""
    shell = _git_shell(tmp_path)
    builder = _builder(tmp_path, shell)
    info = builder.build(SHA)
    assert info.pr == 112 and info.title == "Add the drain"
    assert info.migrations.state == ["001_init", "067_open_signup"] and info.console_built
    folder = builder.path_for(SHA)
    assert read_model(folder / RELEASE_INFO_FILE, ReleaseInfo) == info
    assert not (folder / "web" / "node_modules").exists()
    heavy = [c for c in shell.calls if c["args"][0] in ("uv", "npm")]
    assert heavy and all(c["low_priority"] for c in heavy)
    # Performance plan row 15: bytecode compiled at build, not at first start.
    sync = next(c for c in heavy if c["args"][:2] == ["uv", "sync"])
    assert "--compile-bytecode" in sync["args"]
    assert not (tmp_path / "heavy.lock").exists()
    # A finished build is reused.
    count = len(shell.calls)
    assert builder.build(SHA) == info and len(shell.calls) == count


def test_failed_build_removes_its_folder(tmp_path: Path) -> None:
    """REQ-OPS-CD-15."""
    builder = _builder(tmp_path, _git_shell(tmp_path, npm_ok=False))
    with pytest.raises(BuildFailed, match="build failed"):
        builder.build(SHA)
    assert not builder.path_for(SHA).exists()


def test_prune_keeps_newest_and_pinned(tmp_path: Path) -> None:
    """REQ-OPS-CD-14."""
    builder = _builder(tmp_path, FakeShell())
    for i in range(8):
        sha = f"{i}" * 40
        write_json(
            builder.path_for(sha) / RELEASE_INFO_FILE,
            ReleaseInfo(sha=sha, built_at=T0 + timedelta(minutes=i)),
        )
    removed = builder.prune({"0" * 40}, keep_count=5)
    left = sorted(p.name[0] for p in builder.root.iterdir())
    assert left == ["0", "3", "4", "5", "6", "7"]
    assert sorted(r[0] for r in removed) == ["1", "2"]


def test_mirror_between_and_changed_paths(tmp_path: Path) -> None:
    """REQ-OPS-CD-5, CD-6."""
    shell = FakeShell()
    shell.on(lambda a: "cat-file" in a and "old^{commit}" in a, RunResult(0))
    shell.on(lambda a: "cat-file" in a, RunResult(1))
    shell.on(lambda a: "rev-list" in a, RunResult(0, "c\nb\n"))
    shell.on(lambda a: "diff" in a, RunResult(0, "docs/a.md\nREADME.md\n"))
    mirror = Mirror(shell, tmp_path / "m.git", "u")
    assert mirror.between("old", "c") == ["c", "b"]
    assert "old..c" in shell.commands()[-1]
    assert mirror.changed_paths("old", "c") == ["docs/a.md", "README.md"]
    assert mirror.changed_paths("devcheckout", "c") is None


def test_migrations_in_reads_stems(tmp_path: Path) -> None:
    (tmp_path / "src/stonks/store/migrations_sqlite").mkdir(parents=True)
    (tmp_path / "src/stonks/store/migrations_sqlite/068_drain.sql").write_text("")
    assert migrations_in(tmp_path).state == ["068_drain"]


# ---- rehearsal ---------------------------------------------------------------------


def _rehearsal(tmp_path: Path, shell: FakeShell, http: FakeHttp) -> Rehearsal:
    return Rehearsal(
        shell=shell,
        clock=FakeClock(),
        http=http,
        home=tmp_path / "home",
        backups=tmp_path / "backups",
        port=8011,
    )


def test_rehearsal_copies_the_latest_backup_and_serves_on_a_scratch_port(
    tmp_path: Path, monkeypatch
) -> None:
    """REQ-OPS-CD-17: no secret, a scratch data folder, the rehearsal flag."""
    monkeypatch.setenv("STONKS_SECRET_KEYS", "k1:secret")
    monkeypatch.setenv("EODHD_API_KEY", "vendor-secret")
    backup = tmp_path / "backups" / "b-1"
    (backup / "state").mkdir(parents=True)
    (backup / "manifest.json").write_text("{}")
    (backup / "state" / "state.sqlite").write_text("db")
    seen: dict[str, str] = {}

    def init(args, cwd=None, env=None):
        scratch = Path(env["STONKS_DATA_DIR"])
        seen["copied"] = (scratch / "state.sqlite").read_text()
        return RunResult(0)

    shell = FakeShell()
    shell.on(lambda a: a[1:3] == ["db", "init"], init)
    http = FakeHttp()
    http.on("GET", "http://127.0.0.1:8011/api/health", json_response(200, {"status": "ok"}))
    result = _rehearsal(tmp_path, shell, http).run(tmp_path / "rel", SHA)
    assert result.ok and result.used_backup and seen["copied"] == "db"
    env = shell.spawned[0]["env"]
    assert env[REHEARSAL_ENV] == "1" and env["STONKS_BACKFILL_IN_APP"] == "false"
    assert "STONKS_SECRET_KEYS" not in env and "EODHD_API_KEY" not in env
    assert shell.spawned[0]["args"][-1] == "8011"
    assert not (tmp_path / "home" / "scratch" / SHA[:12]).exists()


def test_rehearsal_fails_on_migration_errors_and_on_no_health(tmp_path: Path) -> None:
    """REQ-OPS-CD-17."""
    shell = FakeShell()
    shell.on(lambda a: a[1:3] == ["db", "init"], RunResult(1, "", "migration 068 failed"))
    assert "migrations failed" in (
        _rehearsal(tmp_path, shell, FakeHttp()).run(tmp_path / "rel", SHA).reason or ""
    )
    shell = FakeShell()
    http = FakeHttp()
    http.on("GET", "http://127.0.0.1:8011/", HttpUnavailable("refused"))
    result = _rehearsal(tmp_path, shell, http).run(tmp_path / "rel", SHA)
    assert not result.ok and "within 60 s" in (result.reason or "")
    shell = FakeShell(proc_factory=lambda: FakeProc(exit_code=1))
    result = _rehearsal(tmp_path, shell, http).run(tmp_path / "rel", SHA)
    assert not result.ok and "exited" in (result.reason or "")


def test_latest_state_backup_needs_a_manifest(tmp_path: Path) -> None:
    (tmp_path / "half" / "state").mkdir(parents=True)
    (tmp_path / "half" / "state" / "state.sqlite").write_text("x")
    assert latest_state_backup(tmp_path) is None


# ---- guards ------------------------------------------------------------------------


def test_resource_guards_name_the_figures() -> None:
    """REQ-OPS-CD-12, CD-14."""
    blockers = resource_blockers(
        FakeProbe(memory_gb=5.2, disk_gb=3), disk_path=Path("."), min_memory_gb=8, min_disk_gb=10
    )
    assert [b.kind for b in blockers] == ["memory", "disk"]
    assert "3.0 GB free" in blockers[1].label
    assert (
        resource_blockers(FakeProbe(), disk_path=Path("."), min_memory_gb=8, min_disk_gb=10) == []
    )


def test_memory_the_running_app_frees_on_restart_counts_as_free() -> None:
    """REQ-OPS-CD-12: the old app's working set comes back when it exits, so a
    busy app (DuckDB cache) cannot hold the gate shut for ever."""
    probe = FakeProbe(memory_gb=6.2, app_gb=8.9)
    assert (
        resource_blockers(
            probe,
            disk_path=Path("."),
            min_memory_gb=8,
            min_disk_gb=10,
            app_port=8001,
            margin_gb=1,
        )
        == []
    )
    assert probe.app_ports == [8001]


def test_memory_gate_names_every_figure_when_it_waits() -> None:
    probe = FakeProbe(memory_gb=3.0, app_gb=5.5)
    blockers = resource_blockers(
        probe, disk_path=Path("."), min_memory_gb=8, min_disk_gb=10, app_port=8001, margin_gb=1
    )
    assert [b.kind for b in blockers] == ["memory"]
    assert blockers[0].label == (
        "Waiting for free memory: 3.0 GB free plus 5.5 GB the running app frees on restart,"
        " less a 1 GB margin, is 7.5 GB, needs 8 GB."
    )


def test_build_needs_its_own_share_above_a_hard_floor() -> None:
    """The build runs beside the old app: it needs its measured share on top
    of a floor that always stays free, whatever the app would free later."""
    ok = FakeProbe(memory_gb=5.0, app_gb=10)
    assert (
        resource_blockers(
            ok,
            disk_path=Path("."),
            min_memory_gb=8,
            min_disk_gb=10,
            app_port=8001,
            margin_gb=1,
            build_gb=2.5,
            floor_gb=2,
        )
        == []
    )
    tight = FakeProbe(memory_gb=4.0, app_gb=10)
    blockers = resource_blockers(
        tight,
        disk_path=Path("."),
        min_memory_gb=8,
        min_disk_gb=10,
        app_port=8001,
        margin_gb=1,
        build_gb=2.5,
        floor_gb=2,
    )
    assert [b.kind for b in blockers] == ["memory"]
    assert blockers[0].label == (
        "Waiting for free memory to build: 4.0 GB free, the build needs about 2.5 GB"
        " and 2 GB must stay free."
    )


def test_heavy_lock_waits_then_times_out_and_removes_itself(tmp_path: Path) -> None:
    """REQ-OPS-CD-13."""
    clock = FakeClock()
    lock = tmp_path / "heavy.lock"
    with heavy_lock(lock, clock):
        assert lock.is_dir()
        with (
            pytest.raises(HeavyLockTimeout),
            heavy_lock(lock, clock, wait_seconds=30, poll_seconds=10),
        ):
            pass
        assert clock.slept == 30
    assert not lock.exists()


def test_heavy_lock_takes_over_a_stale_lock_file(tmp_path: Path) -> None:
    """REQ-OPS-CD-13: other tools sometimes leave the lock as a plain file
    (2026-12-15: the build waited an hour behind one). A stale file is taken
    over like a stale folder; a fresh one is waited for."""
    clock = FakeClock()
    lock = tmp_path / "heavy.lock"
    lock.write_text("pid 1", encoding="utf-8")
    old = (datetime.now(UTC) - timedelta(hours=2)).timestamp()
    os.utime(lock, (old, old))
    with heavy_lock(lock, clock, stale_minutes=45):
        assert lock.is_dir()
    assert not lock.exists() and clock.slept == 0
    lock.write_text("pid 2", encoding="utf-8")
    with (
        pytest.raises(HeavyLockTimeout),
        heavy_lock(lock, clock, stale_minutes=45, wait_seconds=20, poll_seconds=10),
    ):
        pass
    assert lock.is_file() and clock.slept == 20


# ---- self-update -------------------------------------------------------------------


def test_deployer_and_installer_changes() -> None:
    """REQ-OPS-CD-35."""
    assert deployer_changed(["src/stonks/autodeploy/agent.py"])
    assert not deployer_changed(["src/stonks/app/jobs.py"])
    assert deployer_changed(None)
    assert installer_changed(["deploy/pc/supervisor.ps1"])
    assert not installer_changed(["deploy/pc/deploy.example.toml"]) and not installer_changed(None)


def test_hand_over_only_after_the_self_check(tmp_path: Path) -> None:
    """REQ-OPS-CD-35: the old pointer stays for the supervisor's fallback."""
    shell = FakeShell()
    shell.on(lambda a: "self-check" in a, RunResult(1, "", "import agent: boom"))
    update = SelfUpdate(tmp_path, shell)
    write_json(tmp_path / "deployer.json", {"sha": "old", "path": "C:/old"})
    new = ReleasePointer(sha="new", path=str(tmp_path / "new"))
    ok, detail = update.hand_over(new)
    assert not ok and "boom" in detail
    assert update.current().sha == "old"
    shell.rules.clear()
    ok, _ = update.hand_over(new)
    assert ok
    pointer = update.current()
    assert pointer.sha == "new" and pointer.previous is not None and pointer.previous.sha == "old"


@pytest.mark.skipif(sys.platform != "win32", reason="the deployer's probe reads Windows tables")
def test_real_probe_reads_the_working_set_of_the_port_owner() -> None:
    import socket

    from stonks.autodeploy.system import RealSystemProbe

    probe = RealSystemProbe()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = int(sock.getsockname()[1])
        assert probe.app_memory_bytes("127.0.0.1", port) > 10 * 1024**2
    assert probe.app_memory_bytes("127.0.0.1", port) == 0
