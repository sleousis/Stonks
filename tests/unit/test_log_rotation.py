"""The app log rotates by size: at most 10 files of 50 MB (REQ-OPS-OBS-7)."""

from __future__ import annotations

import json
import os
import threading
from datetime import UTC, datetime, timedelta

from stonks.config import LoggingConfig
from stonks.core.clock import FakeClock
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


def test_a_refused_rename_of_the_live_file_keeps_every_older_file(tmp_path, monkeypatch):
    """Only the live file is in use: the older files must not move up one
    place (and off the end) at every line."""
    import os

    path = tmp_path / "app.log"
    (tmp_path / "app.log.1").write_text("one\n")
    (tmp_path / "app.log.2").write_text("two\n")
    log = RotatingLogFile(path, max_bytes=20, files=3)
    real = os.replace

    def refuse_live(src, dst):
        if str(src) == str(path):
            raise PermissionError("in use")
        real(src, dst)

    monkeypatch.setattr(os, "replace", refuse_live)
    for _ in range(5):
        log.write("0123456789\n")
    log.close()
    assert (tmp_path / "app.log.1").read_text() == "one\n"
    assert (tmp_path / "app.log.2").read_text() == "two\n"


def test_a_full_disk_never_raises_into_the_app(tmp_path, monkeypatch):
    path = tmp_path / "app.log"
    log = RotatingLogFile(path, max_bytes=1000, files=3)

    def full():
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(log, "_open", full)
    assert log.write("lost\n") == 5
    monkeypatch.undo()
    log.write("back\n")
    log.close()
    assert path.read_text() == "back\n"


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


def test_the_log_file_is_scrubbed_like_stdout(tmp_path):
    import logging

    from stonks import logging as stonks_logging

    path = tmp_path / "app.log"
    before = stonks_logging._SECRETS
    try:
        stonks_logging.configure_logging("INFO", secrets=["hunter2-long"], file=path)
        stonks_logging.get_logger("t").info("sent", detail="key hunter2-long")
        logging.getLogger("uvicorn.error").warning("failed with %s", "hunter2-long")
        text = path.read_text(encoding="utf-8")
    finally:
        stonks_logging.configure_logging(secrets=before)
    assert "sent" in text and "failed with" in text
    assert "hunter2-long" not in text


def test_the_launchers_set_the_file_through_the_environment(monkeypatch, tmp_path):
    from stonks.config import _overlay_env

    monkeypatch.setenv("STONKS_LOG_FILE", str(tmp_path / "app.log"))
    data: dict = {}
    _overlay_env(data)
    assert data["logging"]["file"] == str(tmp_path / "app.log")


def _aged(path, clock, **kw):
    return RotatingLogFile(path, max_bytes=10**9, files=10, max_age_days=90, clock=clock, **kw)


def test_a_quiet_log_keeps_no_line_past_ninety_days(tmp_path):
    """REQ-QUAL-PRIV-5: size alone would keep these lines for years."""
    start = datetime(2026, 1, 1, tzinfo=UTC)
    clock = FakeClock(start)
    path = tmp_path / "app.log"
    log = _aged(path, clock)
    for day in range(200):
        now = start + timedelta(days=day)
        clock.set(now)
        log.write(json.dumps({"event": "x", "timestamp": now.isoformat()}) + "\n")
        log.flush()
        os.utime(path, (now.timestamp(), now.timestamp()))
        oldest = min(
            datetime.fromisoformat(json.loads(line)["timestamp"])
            for name in _files(path)
            for line in (tmp_path / name).read_text().splitlines()
        )
        assert now - oldest <= timedelta(days=90)
    log.close()
    assert len(_files(path)) > 2


def test_a_restart_reads_the_age_of_the_live_file(tmp_path):
    path = tmp_path / "app.log"
    path.write_text('{"event": "x", "timestamp": "2026-01-01T00:00:00Z"}\n')
    log = _aged(path, FakeClock(datetime(2026, 1, 20, tzinfo=UTC)))
    log.write('{"event": "y", "timestamp": "2026-01-20T00:00:00Z"}\n')
    log.close()
    assert '"y"' in path.read_text() and '"x"' not in path.read_text()
    assert '"x"' in (tmp_path / "app.log.1").read_text()
