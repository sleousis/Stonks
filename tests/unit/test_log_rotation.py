"""The app log rotates by size: at most 10 files of 50 MB (REQ-OPS-OBS-7)."""

from __future__ import annotations

import json
import threading

from stonks.config import LoggingConfig
from stonks.logging import RotatingLogFile


def _files(path):
    return sorted(p.name for p in path.parent.iterdir() if p.name.startswith(path.name))


def test_defaults_keep_ten_files_of_fifty_mb():
    cfg = LoggingConfig()
    assert cfg.file is None
    assert cfg.max_mb == 50 and cfg.files == 10


def test_rotates_past_the_size_and_keeps_the_count(tmp_path):
    path = tmp_path / "app.log"
    log = RotatingLogFile(path, max_bytes=100, files=3)
    for i in range(40):
        log.write(json.dumps({"event": "x", "i": i}) + "\n")
    log.flush()
    log.close()
    assert _files(path) == ["app.log", "app.log.1", "app.log.2"]
    for name in _files(path):
        assert (tmp_path / name).stat().st_size <= 100 + 40
    # The newest line is in the live file, older ones in .1 then .2.
    assert '"i": 39' in path.read_text()


def test_one_file_means_truncate_in_place(tmp_path):
    path = tmp_path / "app.log"
    log = RotatingLogFile(path, max_bytes=50, files=1)
    for _ in range(20):
        log.write("0123456789\n")
    log.close()
    assert _files(path) == ["app.log"]
    assert path.stat().st_size <= 50 + 11


def test_lines_from_many_threads_stay_whole(tmp_path):
    path = tmp_path / "app.log"
    log = RotatingLogFile(path, max_bytes=10_000, files=10)

    def work(n):
        for i in range(200):
            log.write(json.dumps({"t": n, "i": i}) + "\n")

    threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    log.close()
    lines = []
    for name in _files(path):
        lines += (tmp_path / name).read_text().splitlines()
    assert len(lines) == 800
    assert all(json.loads(line) for line in lines)


def test_a_rename_that_fails_keeps_logging(tmp_path, monkeypatch):
    """Windows refuses the rename while another program holds the file open."""
    import os

    path = tmp_path / "app.log"
    log = RotatingLogFile(path, max_bytes=20, files=3)

    def refuse(src, dst):
        raise PermissionError("in use")

    monkeypatch.setattr(os, "replace", refuse)
    for _ in range(5):
        log.write("0123456789\n")
    monkeypatch.undo()
    log.write("after\n")
    log.close()
    assert "after" in "".join((tmp_path / n).read_text() for n in _files(path))


def test_configure_logging_writes_json_lines_to_the_file(tmp_path):
    import structlog

    from stonks.logging import configure_logging, get_logger

    path = tmp_path / "app.log"
    try:
        configure_logging("INFO", file=path, max_mb=1, files=2)
        get_logger("stonks.test.rotation").info("rotation.works", n=1)
        import logging

        logging.getLogger("uvicorn.error").warning("plain stdlib line")
    finally:
        configure_logging("INFO")
        structlog.reset_defaults()
        configure_logging("INFO")
    text = path.read_text()
    assert '"event": "rotation.works"' in text
    assert "plain stdlib line" in text


def test_the_launchers_set_the_file_through_the_environment(monkeypatch, tmp_path):
    from stonks.config import _overlay_env

    monkeypatch.setenv("STONKS_LOG_FILE", str(tmp_path / "app.log"))
    data: dict = {}
    _overlay_env(data)
    assert data["logging"]["file"] == str(tmp_path / "app.log")
