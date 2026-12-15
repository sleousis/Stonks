"""The native app stays off a data folder that moved to Compose (REQ-OPS-DEP-28)."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from stonks.cli import app
from stonks.ops.retired import retired_marker


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "data" / "eodhd"
    folder.mkdir(parents=True)
    monkeypatch.setenv("STONKS_DATA_DIR", str(folder))
    return folder


def _retire(data: Path) -> Path:
    marker = data.parent / "control" / "retired-native"
    marker.parent.mkdir()
    marker.touch()
    return marker


def test_the_marker_sits_next_to_the_data_folder(data: Path) -> None:
    assert retired_marker(data / "state.sqlite") is None
    marker = _retire(data)
    assert retired_marker(data / "state.sqlite") == marker


@pytest.mark.parametrize("command", [["serve"], ["db", "init"]])
def test_a_retired_folder_is_neither_served_nor_migrated(
    data: Path, monkeypatch: pytest.MonkeyPatch, command: list[str]
) -> None:
    def started(*_: object, **__: object) -> None:
        raise AssertionError("the server started")

    monkeypatch.setattr("uvicorn.Server.run", started)
    _retire(data)
    result = CliRunner().invoke(app, command)
    assert result.exit_code == 2
    assert "pc-compose-rollback.md" in " ".join(result.output.split())
    assert list(data.iterdir()) == []


def test_db_init_works_without_the_marker(data: Path) -> None:
    assert CliRunner().invoke(app, ["db", "init"]).exit_code == 0
    assert (data / "state.sqlite").exists()
