"""Chat content never reaches the logs (CHAT-PRIV-3): assistant loggers
redact content keys; other loggers are untouched."""

from __future__ import annotations

import json

import structlog

from stonks.logging import configure_logging, get_logger


def test_chat_loggers_redact_content_and_others_do_not(capsys):
    configure_logging()
    structlog.reset_defaults()
    configure_logging()
    get_logger("stonks.assistant.chat_loop").info("turn", content="my secret plan", turn="t1")
    get_logger("stonks.ingest").info("row", content="kept")
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    chat, other = lines[-2], lines[-1]
    assert chat["content"] == "[redacted]" and chat["turn"] == "t1" and "_chat" not in chat
    assert other["content"] == "kept"
