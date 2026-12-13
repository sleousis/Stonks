"""Setting logging up again keeps the loggers already in use connected.

``structlog`` caches a logger on first use together with the processor list
it found. A second setup (every CLI command runs one) with a new list left
those loggers on the old one, so a later ``capture_logs`` saw nothing from
them and tests passed or failed by their order."""

from __future__ import annotations

from structlog.testing import capture_logs

from stonks.logging import configure_logging, get_logger


def test_a_logger_used_before_a_second_setup_is_still_captured():
    logger = get_logger("stonks.test.reconfigure")
    logger.warning("before")
    configure_logging()
    with capture_logs() as logs:
        logger.warning("after")
    assert [e["event"] for e in logs] == ["after"]
