"""The lab worker's alive file: what the Compose healthcheck reads."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from stonks.lab.offload import __main__ as cli
from stonks.lab.offload.alive import ALIVE_FILE_ENV, AliveFile, is_fresh
from stonks.lab.offload.queue import LabQueue
from stonks.lab.offload.settings import LabOffloadSettings
from stonks.lab.offload.worker import LabWorker
from stonks.store.state import SqliteState


def test_touch_creates_the_file_and_its_folder(tmp_path):
    path = tmp_path / "sub" / "lab-worker.alive"
    AliveFile(path).touch()
    assert path.exists()
    assert is_fresh(path, max_age_seconds=60)


def test_a_missing_file_is_not_fresh(tmp_path):
    assert not is_fresh(tmp_path / "nothing", max_age_seconds=60)


def test_an_old_file_is_not_fresh(tmp_path):
    path = tmp_path / "lab-worker.alive"
    AliveFile(path).touch()
    old = time.time() - 600
    os.utime(path, (old, old))
    assert not is_fresh(path, max_age_seconds=120)
    assert is_fresh(path, max_age_seconds=900)


def test_a_touch_that_fails_never_raises(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    # A folder cannot be made under a file: the touch logs and carries on.
    AliveFile(blocker / "lab-worker.alive").touch()


def test_from_env_is_none_without_the_variable():
    assert AliveFile.from_env({}) is None
    assert AliveFile.from_env({ALIVE_FILE_ENV: "  "}) is None
    alive = AliveFile.from_env({ALIVE_FILE_ENV: "/tmp/lab-worker.alive"})
    assert alive is not None
    assert alive.path == Path("/tmp/lab-worker.alive")


@pytest.fixture
def queue(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    return LabQueue(path)


class _Runner:
    store = None


class _Context:
    snapshots = None


def test_an_idle_worker_touches_the_alive_file_on_every_poll(tmp_path, queue):
    path = tmp_path / "lab-worker.alive"
    worker = LabWorker(
        LabOffloadSettings(),
        runner=_Runner(),  # type: ignore[arg-type]
        context=_Context(),  # type: ignore[arg-type]
        queue=queue,
        worker_id="w1",
        alive=AliveFile(path),
    )
    assert worker.run_once() is None  # nothing queued
    assert is_fresh(path, max_age_seconds=60)
    old = time.time() - 600
    os.utime(path, (old, old))
    worker.run_once()
    assert is_fresh(path, max_age_seconds=60)


def test_the_alive_command_exits_0_when_fresh_and_1_when_stale(tmp_path, capsys):
    path = tmp_path / "lab-worker.alive"
    assert cli.main(["alive", "--file", str(path), "--max-age", "60"]) == cli.EXIT_UNHEALTHY
    AliveFile(path).touch()
    assert cli.main(["alive", "--file", str(path), "--max-age", "60"]) == cli.EXIT_OK


def test_the_alive_command_reads_the_file_from_the_environment(tmp_path, monkeypatch):
    path = tmp_path / "lab-worker.alive"
    AliveFile(path).touch()
    monkeypatch.setenv(ALIVE_FILE_ENV, str(path))
    assert cli.main(["alive"]) == cli.EXIT_OK


def test_the_alive_command_loads_no_settings(tmp_path, monkeypatch):
    # The healthcheck runs every 30 s: it must stay a cheap file stat.
    def boom(*a, **k):
        raise AssertionError("settings loaded")

    monkeypatch.setattr(cli, "_settings", boom)
    path = tmp_path / "lab-worker.alive"
    AliveFile(path).touch()
    assert cli.main(["alive", "--file", str(path)]) == cli.EXIT_OK
