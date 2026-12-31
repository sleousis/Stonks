"""Which ``.env`` a start reads (REQ-OPS-DEP-37): the one of its own checkout
or install, or the one ``STONKS_ENV_FILE`` names, never one from a folder
above. Each case runs the real module in a new process, inside temp folders
that look like a checkout with a worktree in it."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from stonks import env_secrets

_CHILD = """
import json, os
from stonks import env_secrets
env_secrets.load_env()
env_secrets.load_env()
names = ("STONKS_DATA_DIR", "EODHD_API_KEY")
print(json.dumps({"module": env_secrets.__file__, **{n: os.environ.get(n) for n in names}}))
"""


def _package(folder: Path) -> Path:
    """The real ``env_secrets`` as the only module of a ``stonks`` in ``folder``."""
    package = folder / "stonks"
    package.mkdir(parents=True)
    (package / "__init__.py").touch()
    (package / "config.py").write_text("ENV_ONLY_SECRETS = ()\n", encoding="utf-8")
    shutil.copy(env_secrets.__file__, package / "env_secrets.py")
    return folder


def _checkout(root: Path) -> Path:
    _package(root / "src")
    (root / "pyproject.toml").write_text('[project]\nname = "stonks"\n', encoding="utf-8")
    return root


def _env_file(folder: Path, data: str, name: str = ".env") -> Path:
    path = folder / name
    path.write_text(f"STONKS_DATA_DIR={data}\n", encoding="utf-8")
    return path


def _start(imports: Path, cwd: Path, **env: str) -> tuple[dict[str, str | None], str]:
    done = subprocess.run(
        [sys.executable, "-c", _CHILD],
        cwd=cwd,
        env={**os.environ, "PYTHONPATH": str(imports), **env},
        capture_output=True,
        text=True,
        check=True,
    )
    seen = json.loads(done.stdout)
    assert Path(seen["module"]).is_relative_to(imports), "the copy ran, not this checkout"
    return seen, done.stderr


@pytest.fixture
def main_checkout(tmp_path: Path) -> Path:
    root = _checkout(tmp_path / "main")
    _env_file(root, "main-data")
    return root


@pytest.fixture
def worktree(main_checkout: Path) -> Path:
    return _checkout(main_checkout / ".claude" / "worktrees" / "lane")


def test_a_checkout_reads_its_own_file_from_any_folder(main_checkout, tmp_path):
    away = tmp_path / "away"
    away.mkdir()
    for cwd in (main_checkout, away):
        seen, said = _start(main_checkout / "src", cwd)
        assert seen["STONKS_DATA_DIR"] == "main-data"
        assert said == ""


def test_a_worktree_never_reads_the_file_of_the_checkout_around_it(worktree, main_checkout):
    for cwd in (worktree, main_checkout):
        seen, said = _start(worktree / "src", cwd)
        assert seen["STONKS_DATA_DIR"] is None
        assert str(main_checkout / ".env") in said
        assert "STONKS_ENV_FILE" in said
        assert len(said.splitlines()) == 1, "said once, in one line"
        assert "main-data" not in said


def test_a_worktree_with_its_own_file_reads_that_one(worktree):
    _env_file(worktree, "lane-data")
    seen, said = _start(worktree / "src", worktree)
    assert seen["STONKS_DATA_DIR"] == "lane-data"
    assert said == ""


def test_nothing_is_said_when_the_data_folder_is_named(worktree):
    seen, said = _start(worktree / "src", worktree, STONKS_DATA_DIR="named")
    assert seen["STONKS_DATA_DIR"] == "named"
    assert said == ""


def test_the_working_folder_is_never_searched(worktree, tmp_path):
    away = tmp_path / "away"
    away.mkdir()
    _env_file(away, "away-data")
    seen, _ = _start(worktree / "src", away)
    assert seen["STONKS_DATA_DIR"] is None


@pytest.mark.parametrize("packages", ["Lib/site-packages", "lib/python3.13/site-packages"])
def test_an_installed_copy_reads_the_file_next_to_its_venv(tmp_path, packages):
    app = tmp_path / "outer" / "app"
    imports = _package(app / ".venv" / packages)
    (app / ".venv" / "pyvenv.cfg").touch()
    _env_file(tmp_path / "outer", "outer-data")
    seen, said = _start(imports, tmp_path)
    assert seen["STONKS_DATA_DIR"] is None
    assert "outer" in said

    _env_file(app, "app-data")
    seen, said = _start(imports, tmp_path)
    assert seen["STONKS_DATA_DIR"] == "app-data"
    assert said == ""


def test_a_copy_outside_any_project_reads_no_file(tmp_path):
    imports = _package(tmp_path / "loose")
    _env_file(tmp_path, "loose-data")
    seen, said = _start(imports, tmp_path)
    assert seen["STONKS_DATA_DIR"] is None
    assert str(tmp_path / ".env") in said


def test_a_named_file_wins_and_is_the_only_one_read(worktree, tmp_path):
    _env_file(worktree, "lane-data")
    named = tmp_path / "prod.env"
    named.write_text("EODHD_API_KEY=k\n", encoding="utf-8")
    seen, _ = _start(worktree / "src", worktree, STONKS_ENV_FILE=str(named))
    assert seen["EODHD_API_KEY"] == "k"
    assert seen["STONKS_DATA_DIR"] is None


def test_a_value_already_set_wins_over_the_file(main_checkout):
    seen, _ = _start(main_checkout / "src", main_checkout, STONKS_DATA_DIR="set")
    assert seen["STONKS_DATA_DIR"] == "set"


def test_a_named_file_that_is_missing_stops_the_start(tmp_path, monkeypatch):
    monkeypatch.setenv("STONKS_ENV_FILE", str(tmp_path / "gone.env"))
    with pytest.raises(env_secrets.SecretFileError, match=r"STONKS_ENV_FILE.*gone\.env"):
        env_secrets.load_env()


def test_the_cli_says_a_missing_named_file_in_one_line(tmp_path, monkeypatch, capsys):
    from stonks import cli

    monkeypatch.setenv("STONKS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("STONKS_ENV_FILE", str(tmp_path / "gone.env"))
    monkeypatch.setattr("sys.argv", ["stonks", "db", "init"])
    with pytest.raises(SystemExit) as stop:
        cli.main()
    assert stop.value.code == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert "STONKS_ENV_FILE names" in err
    assert not (tmp_path / "data").exists()
