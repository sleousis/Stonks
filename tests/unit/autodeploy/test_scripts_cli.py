"""The PowerShell launchers, the example settings, the import rule and the
CLI (REQ-OPS-CD-2, CD-13, CD-31, CD-33, CD-35, CD-54, CD-55)."""

from __future__ import annotations

import ast
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from stonks.autodeploy import cli
from stonks.autodeploy.settings import DeploySettings, load_settings, read_env_file

ROOT = Path(__file__).resolve().parents[3]
PC = ROOT / "deploy" / "pc"
PACKAGE = ROOT / "src" / "stonks" / "autodeploy"


def _text(name: str) -> str:
    return (PC / name).read_text(encoding="utf-8")


def test_example_settings_load() -> None:
    """The shipped example is valid and has the design's limits."""
    data = tomllib.loads(_text("deploy.example.toml"))
    settings = DeploySettings(**data["deploy"])
    assert settings.port == 8001 and settings.rehearsal_port == 8011
    assert settings.min_free_memory_gb == 8 and settings.drain_deadline_seconds == 600
    assert settings.app_env["STONKS_BACKFILL_IN_APP"] == "true"


def test_example_app_env_keeps_the_owner_launcher_settings() -> None:
    """REQ-OPS-CD-13: after the cutover the app gets the same non-secret
    environment the owner's launcher (data/run-app.ps1) gave it. Without the
    in-process scheduler no tick, health check or backup would run."""
    data = tomllib.loads(_text("deploy.example.toml"))
    env = DeploySettings(**data["deploy"]).app_env
    assert env["STONKS_SCHEDULER_BACKEND"] == "in_process"
    assert env["STONKS_EODHD_PLAN"] == "all_in_one"
    assert env["STONKS_BACKFILL_IN_APP"] == "true"
    assert env["STONKS_BACKFILL_AUTO_START"] == "true"


def test_required_checks_match_the_workflow_job_names() -> None:
    """REQ-OPS-CD-2: a renamed CI job would make every deploy wait 60 min."""
    jobs: set[str] = set()
    for workflow in (ROOT / ".github" / "workflows").glob("*.yml"):
        in_jobs = False
        for line in workflow.read_text(encoding="utf-8").splitlines():
            if line.startswith("jobs:"):
                in_jobs = True
                continue
            if (
                in_jobs
                and line.startswith("  ")
                and not line.startswith("   ")
                and line.rstrip().endswith(":")
            ):
                jobs.add(line.strip()[:-1])
    assert set(DeploySettings().required_checks) <= jobs


def test_launcher_restarts_on_75_waits_for_hold_and_stop() -> None:
    """REQ-OPS-CD-54, section 12.4."""
    text = _text("run-app.ps1")
    assert "-eq 75" in text
    assert "'hold'" in text and "'stop'" in text
    assert "TotalMinutes -ge 30" in text
    assert "launcher.json" in text
    assert "STONKS_DEPLOY_AWAIT_RELEASE" in text


@pytest.mark.parametrize(
    "name", ["run-app.ps1", "restart-app.ps1", "supervisor.ps1", "install.ps1"]
)
def test_no_script_kills_the_app(name: str) -> None:
    """REQ-OPS-CD-55: Stop-ScheduledTask or a process kill only by Force."""
    lines = _text(name).splitlines()
    text = " ".join(line for line in lines if not line.lstrip().startswith("#"))
    assert "Stop-ScheduledTask" not in text
    assert "Stop-Process" not in text and "taskkill" not in text.lower()


def test_install_registers_a_hidden_limited_task() -> None:
    """REQ-OPS-CD-33: no admin, no window, at sign-in and every 5 minutes."""
    text = _text("install.ps1")
    assert "-LogonType Interactive -RunLevel Limited" in text
    assert "--headless" in text and "-WindowStyle Hidden" in text
    assert "-MultipleInstances IgnoreNew" in text
    assert "-AtLogOn" in text and "New-TimeSpan -Minutes 5" in text
    assert "Highest" not in text
    assert "Remove-Item -Recurse" not in text


def test_install_compiles_bytecode_when_it_syncs() -> None:
    """Performance plan row 15: the first start after install is not slowed
    by compiling every module."""
    text = _text("install.ps1")
    syncs = [line for line in text.splitlines() if "'sync'" in line]
    assert syncs and all("'--compile-bytecode'" in line for line in syncs)


def test_uninstall_keeps_the_deploy_home() -> None:
    text = _text("uninstall.ps1")
    assert "Remove-Item" not in text
    assert "Stop-ScheduledTask -TaskName 'Stonks deployer'" in text
    assert "Stop-ScheduledTask -TaskName 'Stonks app'" not in text


@pytest.mark.skipif(
    sys.platform != "win32" or shutil.which("powershell") is None, reason="Windows PowerShell"
)
@pytest.mark.parametrize(
    "name", ["run-app.ps1", "restart-app.ps1", "supervisor.ps1", "install.ps1", "uninstall.ps1"]
)
def test_scripts_parse(name: str) -> None:
    """The scripts parse in Windows PowerShell 5.1 (no syntax errors)."""
    command = (
        "$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile("
        f"'{PC / name}', [ref]$null, [ref]$e); if ($e) {{ $e | ForEach-Object {{ $_.Message }}; exit 1 }}"
    )
    done = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        timeout=120,
        creationflags=0x08000000,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr


def test_deployer_imports_only_stdlib_pydantic_and_itself() -> None:
    """Design section 13: the deployer never imports the app."""
    allowed = set(sys.stdlib_module_names) | {"pydantic", "httpx2", "__future__"}
    for path in PACKAGE.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
            for name in names:
                top = name.split(".")[0]
                if name.startswith("stonks."):
                    assert name.startswith("stonks.autodeploy"), f"{path.name} imports {name}"
                else:
                    assert top in allowed, f"{path.name} imports {name}"


def test_env_file_parsing(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("# c\nA=1\nexport B=\"two words\"\nC='3'\nbad line\n", encoding="utf-8")
    assert read_env_file(env) == {"A": "1", "B": "two words", "C": "3"}


def _home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    env = tmp_path / "app.env"
    env.write_text("STONKS_DEPLOY_TOKEN=t\n", encoding="utf-8")
    (home / "deploy.toml").write_text(
        f'[deploy]\nenv_file = "{env.as_posix()}"\ndata_dir = "{(tmp_path / "data").as_posix()}"\n',
        encoding="utf-8",
    )
    return home


def test_cli_self_check(tmp_path: Path, capsys) -> None:
    """REQ-OPS-CD-35: the self-check a new deployer copy must pass."""
    home = _home(tmp_path)
    assert cli.main(["--home", str(home), "self-check"]) == 0
    assert "self-check ok" in capsys.readouterr().out
    assert cli.main(["--home", str(tmp_path / "missing"), "self-check"]) == 1


def test_cli_without_settings_says_what_to_do(tmp_path: Path, capsys) -> None:
    assert cli.main(["--home", str(tmp_path), "status"]) == 2
    assert "install.ps1" in capsys.readouterr().err


def test_cli_pause_without_a_running_deployer(tmp_path: Path, capsys) -> None:
    """REQ-OPS-CD-31: the pause works while the deployer is down."""
    home = _home(tmp_path)
    assert load_settings(home).port == 8001
    assert cli.main(["--home", str(home), "pause", "--reason", "demo"]) == 0
    assert (home / "paused.json").exists()
    assert cli.main(["--home", str(home), "status"]) == 0
    assert cli.main(["--home", str(home), "resume"]) == 0
    assert not (home / "paused.json").exists()
    out = capsys.readouterr().out
    assert "pause: done" in out


def test_cli_rollback_restore_needs_the_phrase(tmp_path: Path) -> None:
    """REQ-OPS-CD-23."""
    from stonks.autodeploy.contract import ReleasePointer
    from stonks.autodeploy.files import write_json

    home = _home(tmp_path)
    write_json(home / "previous.json", ReleasePointer(sha="p" * 40, path=str(tmp_path / "p")))
    code = cli.main(
        ["--home", str(home), "rollback", "--reason", "x", "--restore", "b1", "--confirm", "yes"]
    )
    assert code == 1
    record = (home / "history.jsonl").read_text(encoding="utf-8")
    assert "RESTORE AND ROLL BACK" in record and '"failed_down"' in record
