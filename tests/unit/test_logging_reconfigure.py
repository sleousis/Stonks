"""Setting logging up again keeps the loggers already in use connected.

``structlog`` caches a logger on first use together with the processor list
it found. A second setup (every CLI command runs one) with a new list left
those loggers on the old one, so a later ``capture_logs`` saw nothing from
them and tests passed or failed by their order."""

from __future__ import annotations

import contextlib
import io

from structlog.testing import capture_logs

from stonks.logging import configure_logging, get_logger


def test_a_logger_used_before_a_second_setup_is_still_captured():
    logger = get_logger("stonks.test.reconfigure")
    logger.warning("before")
    configure_logging()
    with capture_logs() as logs:
        logger.warning("after")
    assert [e["event"] for e in logs] == ["after"]


def test_a_cached_logger_writes_to_stdout_as_it_is_now(tmp_path):
    """The logger keeps no stream of its own: one first used while stdout was
    replaced, or while a log file was set, does not stay with it."""
    logger = get_logger("stonks.test.stdout")
    first, second = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(first):
        logger.warning("one")
    path = tmp_path / "app.log"
    try:
        configure_logging(file=path)
        logger.warning("two")
    finally:
        configure_logging()
    with contextlib.redirect_stdout(second):
        logger.warning("three")
    assert "one" in first.getvalue() and "three" not in first.getvalue()
    assert "two" in path.read_text(encoding="utf-8")
    assert "three" in second.getvalue()
