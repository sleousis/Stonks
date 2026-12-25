"""The one-command local upgrade (REQ-OPS-DEP-18): drain, stop, verified
backup, checkout, ``uv sync``, ``db init``, start, health, and the way back
to the previous tag and data when health fails within 180 s. A fake runner
stands in for every command: nothing here runs git, uv or a server."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from tools.upgrade import (
    DEFAULT_START,
    DEFAULT_STOP,
    HEALTH_TIMEOUT_S,
    Result,
    Upgrade,
    UpgradeConfig,
    default_upgrades_dir,
    main,
)

BACKUP = "stonks-20261215T050000Z"


class FakeHost:
    """Commands in, results out. ``fail`` maps a command's first words to an
    exit code; ``health`` is what each health check answers, in turn."""

    def __init__(self, *, health: Sequence[bool] = (True,), previous_tag: str = "v1.1.0") -> None:
        self.commands: list[str] = []
        self.fail: dict[str, int] = {}
        self.health = list(health)
        self.previous_tag = previous_tag
        self.now = 0.0

    def __call__(self, cmd: Sequence[str]) -> Result:
        line = " ".join(cmd)
        self.commands.append(line)
        for prefix, code in self.fail.items():
            if line.startswith(prefix):
                return Result(code, f"{prefix} went wrong")
        if line.startswith("git describe"):
            return Result(0, f"{self.previous_tag}\n") if self.previous_tag else Result(128, "")
        if line.startswith("git rev-parse HEAD"):
            return Result(0, "abc123\n")
        if line.startswith("uv run stonks backup backup"):
            return Result(0, f"backup {BACKUP} written to D:/backups/upgrades/{BACKUP}\n")
        return Result(0, "")

    def healthy(self) -> bool:
        return self.health.pop(0) if len(self.health) > 1 else self.health[0]

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _upgrade(host: FakeHost, **config) -> Upgrade:
    cfg = UpgradeConfig(target="v1.2.0", backup_dir=Path("D:/backups/upgrades"), **config)
    return Upgrade(cfg, host, host.healthy, clock=host.clock, sleep=host.sleep, say=lambda _: None)


def _index(commands: list[str], prefix: str) -> int:
    return next(i for i, c in enumerate(commands) if c.startswith(prefix))


def test_an_upgrade_drains_stops_backs_up_checks_out_migrates_starts_and_checks_health():
    host = FakeHost()
    report = _upgrade(host).run()
    assert report.outcome == "upgraded" and report.exit_code == 0
    assert report.previous == "v1.1.0" and report.backup_id == BACKUP
    order = [
        "uv run stonks ops drain --reason upgrade to v1.2.0 --server http://127.0.0.1:8001",
        " ".join(DEFAULT_STOP),
        "uv run stonks backup backup --no-prune --dest",
        "git -c advice.detachedHead=false checkout --quiet v1.2.0",
        "uv sync --frozen",
        "uv run stonks db init",
        " ".join(DEFAULT_START),
    ]
    positions = [_index(host.commands, step) for step in order]
    assert positions == sorted(positions)
    assert not any("restore" in c for c in host.commands)


def test_a_failed_health_check_goes_back_to_the_previous_tag_and_data():
    host = FakeHost(health=[False])
    host.health = [False] * 100  # the new version never answers
    calls = {"n": 0}

    def health() -> bool:
        calls["n"] += 1
        # the new version: never; the previous one, after the rollback: at once
        return "uv run stonks backup restore" in " ".join(host.commands)

    cfg = UpgradeConfig(target="v1.2.0", backup_dir=Path("D:/backups/upgrades"))
    report = Upgrade(
        cfg, host, health, clock=host.clock, sleep=host.sleep, say=lambda _: None
    ).run()
    assert report.outcome == "rolled_back" and report.exit_code == 2
    assert "no healthy answer within 180 s" in (report.problem or "")
    # waited the whole 180 s before giving up, no longer
    assert HEALTH_TIMEOUT_S <= host.now < HEALTH_TIMEOUT_S + 10
    tail = host.commands[_index(host.commands, "uv run stonks db init") :]
    assert [c for c in tail if not c.startswith("powershell")] == [
        "uv run stonks db init",
        "git -c advice.detachedHead=false checkout --quiet v1.1.0",
        "uv sync --frozen",
        "uv run stonks backup restore stonks-20261215T050000Z --force --reason "
        "upgrade to v1.2.0 failed --dest " + str(Path("D:/backups/upgrades")),
    ]
    assert tail.count(" ".join(DEFAULT_STOP)) == 1
    assert tail[-1] == " ".join(DEFAULT_START)


def test_a_failed_migration_rolls_back_before_the_app_starts():
    host = FakeHost()
    host.fail["uv run stonks db init"] = 1
    report = _upgrade(host).run()
    assert report.outcome == "rolled_back"
    assert "apply its migrations failed" in (report.problem or "")
    restore = _index(host.commands, "uv run stonks backup restore")
    assert host.commands[restore - 2].endswith("checkout --quiet v1.1.0")


def test_a_rollback_that_stays_unhealthy_says_so():
    host = FakeHost(health=[False])
    report = _upgrade(host).run()
    assert report.outcome == "rollback_failed" and report.exit_code == 3
    assert "did not answer health either" in (report.problem or "")


def test_a_refused_drain_changes_nothing():
    """The drain refuses while the intraday engine runs or a live book has
    tickets in its submit window (REQ-OPS-DEP-17): nothing is stopped."""
    host = FakeHost()
    host.fail["uv run stonks ops drain"] = 1
    report = _upgrade(host).run()
    assert report.outcome == "refused" and report.exit_code == 1
    assert " ".join(DEFAULT_STOP) not in host.commands
    assert not any(c.startswith(("uv run stonks backup", "git -c")) for c in host.commands)


def test_a_failed_backup_starts_the_old_version_again_and_changes_nothing():
    host = FakeHost()
    host.fail["uv run stonks backup backup"] = 1
    report = _upgrade(host).run()
    assert report.outcome == "refused"
    assert host.commands[-1] == " ".join(DEFAULT_START)
    assert not any(c.startswith("git -c") for c in host.commands)


def test_a_checkout_with_changes_is_refused_first():
    host = FakeHost()

    def dirty(cmd: Sequence[str]) -> Result:
        if " ".join(cmd).startswith("git status"):
            host.commands.append(" ".join(cmd))
            return Result(0, " M src/stonks/cli.py\n")
        return FakeHost.__call__(host, cmd)

    cfg = UpgradeConfig(target="v1.2.0")
    report = Upgrade(cfg, dirty, host.healthy, say=lambda _: None).run()
    assert report.outcome == "refused"
    assert "has changes" in (report.problem or "")
    assert not any("drain" in c for c in host.commands)


def test_an_unknown_tag_is_refused_before_the_drain():
    host = FakeHost()
    host.fail["git rev-parse --verify"] = 1
    report = _upgrade(host).run()
    assert report.outcome == "refused"
    assert not any("drain" in c for c in host.commands)


def test_a_checkout_on_no_tag_goes_back_to_its_commit():
    host = FakeHost(health=[False, True], previous_tag="")
    host.fail["uv run stonks db init"] = 1
    report = _upgrade(host).run()
    assert report.previous == "abc123"
    assert any(c.endswith("checkout --quiet abc123") for c in host.commands)


def test_the_extras_the_install_uses_are_kept_on_the_way_there_and_back():
    """A plain ``uv sync`` removes an extra nobody names, and an off-site
    copy over SFTP would stop after the upgrade."""
    host = FakeHost()
    host.fail["uv run stonks db init"] = 1
    report = _upgrade(host, extras=["sftp", "chronos"]).run()
    assert report.outcome == "rolled_back"
    syncs = [c for c in host.commands if c.startswith("uv sync")]
    assert syncs == ["uv sync --frozen --extra sftp --extra chronos"] * 2


def test_the_backup_folder_is_read_in_a_child_process():
    asked: list[Sequence[str]] = []

    def run(cmd: Sequence[str]) -> Result:
        asked.append(cmd)
        return Result(0, "a log line\nbackup-root=D:/backups\n")

    assert default_upgrades_dir(run) == Path("D:/backups/upgrades")
    assert list(asked[0][:3]) == ["uv", "run", "python"]
    assert default_upgrades_dir(lambda cmd: Result(1, "no settings")) is None
    assert default_upgrades_dir(lambda cmd: Result(0, "nothing useful")) is None


def test_the_upgrade_loads_no_package_it_is_about_to_replace():
    """Windows locks a loaded compiled module, so ``uv sync`` could not
    replace it. The tool itself stays on the standard library."""
    code = (
        "import sys, tools.upgrade;"
        "print([m for m in ('stonks', 'pydantic_core', 'duckdb', 'numpy') if m in sys.modules])"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        cwd=Path(__file__).parents[2],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert out.stdout.strip() == "[]"


def test_main_needs_a_target(capsys):
    with pytest.raises(SystemExit):
        main([])
