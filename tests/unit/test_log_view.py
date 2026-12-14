"""The admin log view (REQ-OPS-OBS-8): the last lines of this process,
filtered by level and run, with no email and no secret in any of them."""

from __future__ import annotations

import json
import logging

import pytest
import structlog

from stonks.accounts import Role
from stonks.app.log_view import MAX_LOG_LINES, LogViewService
from stonks.auth.errors import PermissionDenied
from stonks.log_buffer import LOG_BUFFER, BufferHandler, LogBuffer
from stonks.logging import configure_logging
from tests.integration.auth.helpers import session_principal

ADMIN = session_principal("u_admin", Role.ADMIN)
SECRET = "vendor-key-9f8e7d"


def _service(buffer: LogBuffer) -> LogViewService:
    return LogViewService(secrets=lambda: [SECRET], buffer=buffer)


def _add(buffer: LogBuffer, event: str, level: str = "info", **fields) -> None:
    line = {"event": event, "level": level, "timestamp": "2026-12-13T10:00:00Z", **fields}
    buffer.add(json.dumps(line), level)


def test_every_structlog_line_lands_in_the_buffer(capsys):
    configure_logging(level="INFO")
    LOG_BUFFER.clear()
    structlog.get_logger("stonks.test").info("tick_done", run_id="r_1")
    printed = capsys.readouterr().out.strip()
    assert [line for _, line in LOG_BUFFER.snapshot()] == [printed]


def test_library_warnings_land_in_the_buffer_once():
    configure_logging(level="INFO")
    configure_logging(level="INFO")
    handlers = [h for h in logging.getLogger().handlers if isinstance(h, BufferHandler)]
    assert len(handlers) == 1
    buffer_line = logging.LogRecord("uvicorn.error", logging.ERROR, "", 0, "bad %s", ("x",), None)
    LOG_BUFFER.clear()
    handlers[0].handle(buffer_line)
    [(_, line)] = LOG_BUFFER.snapshot()
    assert json.loads(line)["event"] == "bad x"


def test_newest_first_and_at_most_500():
    buffer = LogBuffer()
    for i in range(700):
        _add(buffer, f"e{i}")
    view = _service(buffer).read(ADMIN)
    assert MAX_LOG_LINES == 500 == len(view.lines)
    assert view.lines[0].event == "e699" and view.lines[-1].event == "e200"
    assert [x.event for x in _service(buffer).read(ADMIN, limit=2).lines] == ["e699", "e698"]


def test_an_error_outlives_a_flood_of_request_lines():
    buffer = LogBuffer(max_lines=10, max_problems=5)
    _add(buffer, "tick_failed", "error")
    for i in range(50):
        _add(buffer, f"e{i}")
    lines = _service(buffer).read(ADMIN, level="error").lines
    assert [x.event for x in lines] == ["tick_failed"]


def test_level_means_that_level_and_above():
    buffer = LogBuffer()
    for level in ("debug", "info", "warning", "error", "critical"):
        _add(buffer, level, level)
    read = _service(buffer).read
    assert [x.event for x in read(ADMIN, level="warning").lines] == ["critical", "error", "warning"]
    assert len(read(ADMIN).lines) == 5


@pytest.mark.parametrize("field", ["run_id", "tick_id", "job_id", "request_id"])
def test_one_run_is_found_by_any_of_its_ids(field):
    buffer = LogBuffer()
    _add(buffer, "mine", **{field: "abc_1"})
    _add(buffer, "other", **{field: "abc_12"})
    [line] = _service(buffer).read(ADMIN, run_id=" abc_1 ").lines
    assert line.event == "mine" and line.run_id == "abc_1" and line.fields == {}


def test_no_email_and_no_secret_in_any_part_of_a_line():
    buffer = LogBuffer()
    _add(
        buffer,
        f"mail to eve@example.com with {SECRET}",
        "error",
        email="evelyn",
        display_name="Eve Adams",
        session_token="plain words",
        chat_id=123456,
        path="/api/users/eve%40example.com",
        nested={"who": ["josé@пример.example"], "api_key": "x", "eve@example.com": 1},
        detail="url?invite_token=abc123&password=hunter2",
        exception=f"Traceback\nValueError: Bearer {SECRET}xyz for eve@example.com",
        tokens_pruned=3,
    )
    [line] = _service(buffer).read(ADMIN).lines
    text = line.model_dump_json()
    for leak in (
        "eve@",
        "eve%",
        "Eve",
        "evelyn",
        "jos",
        "пример",
        SECRET,
        "123456",
        "plain words",
        "abc123",
        "hunter2",
    ):
        assert leak not in text, leak
    assert line.fields["tokens_pruned"] == "3"
    assert line.exception is not None and line.exception.startswith("Traceback")


def test_a_line_that_is_not_json_is_shown_redacted():
    buffer = LogBuffer()
    buffer.add("plain eve@example.com", "info")
    [line] = _service(buffer).read(ADMIN).lines
    assert line.event == "plain ***" and line.at is None


def test_only_an_admin_reads_it():
    with pytest.raises(PermissionDenied):
        _service(LogBuffer()).read(session_principal("u_t", Role.TRADER))
