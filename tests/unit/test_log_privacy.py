"""Log lines carry ids, never emails, names or broker account numbers
(REQ-OPS-OBS-10)."""

from __future__ import annotations

import ast
import io
import json
import logging
from pathlib import Path

import pytest
import structlog

from stonks.log_privacy import PRIVATE_KEYS, ScrubbingFormatter, scrub_text
from stonks.logging import configure_logging, get_logger

SRC = Path(__file__).parents[2] / "src" / "stonks"


@pytest.mark.parametrize(
    ("text", "clean"),
    [
        ("no mail to jo.doe+x@example.co.uk today", "no mail to [email] today"),
        ("account DU1234567 refused", "account [account] refused"),
        ("U7654321: no permission", "[account]: no permission"),
        ("IBAN DE89370400440532013000", "IBAN [account]"),
        ("user usr_1a2b, AAPL.US, US0378331005, tick_8f", None),
        ("at 2026-12-13T19:02:25Z in 12 ms", None),
    ],
)
def test_scrub_text(text, clean):
    assert scrub_text(text) == (text if clean is None else clean)


def test_structured_lines_are_scrubbed(capsys):
    configure_logging(level="INFO")
    structlog.get_logger("t").warning(
        "mail.failed",
        error="550 jo@example.com unknown",
        email="jo@example.com",
        display_name="Jo Doe",
        user_id="usr_1",
        nested={"account_number": "DU1234567", "rows": ["DU1234567", 3]},
    )
    row = json.loads(capsys.readouterr().out.strip())
    assert row["error"] == "550 [email] unknown"
    assert row["email"] == "[redacted]"
    assert row["display_name"] == "[redacted]"
    assert row["user_id"] == "usr_1"
    assert row["nested"] == {"account_number": "[redacted]", "rows": ["[account]", 3]}


def test_tracebacks_are_scrubbed(capsys):
    configure_logging(level="INFO")
    try:
        raise ValueError("no account DU1234567 for jo@example.com")
    except ValueError:
        get_logger("stonks.t").exception("boom")
    out = capsys.readouterr().out
    assert "DU1234567" not in out and "jo@example.com" not in out
    assert "ValueError" in out


def test_library_lines_are_scrubbed():
    record = logging.LogRecord(
        "ib_async", logging.INFO, __file__, 1, "synced %s", ("DU1234567",), None
    )
    formatter = ScrubbingFormatter(logging.Formatter("%(message)s"))
    assert formatter.format(record) == "synced [account]"


def test_uvicorns_own_handler_is_scrubbed_once(monkeypatch):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logger = logging.getLogger("uvicorn")
    monkeypatch.setattr(logger, "handlers", [handler])
    monkeypatch.setattr(logger, "propagate", False)
    configure_logging()
    configure_logging()
    logger.error("refused jo@example.com")
    assert stream.getvalue() == "ERROR refused [email]\n"


def test_no_log_call_names_a_private_field():
    """The scrubber is the net. The code itself does not log these either."""
    found = []
    for path in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            owner = node.func.value
            name = owner.id if isinstance(owner, ast.Name) else getattr(owner, "attr", "")
            if name not in ("_log", "log", "logger", "_logger"):
                continue
            found += [
                f"{path.relative_to(SRC)}:{node.lineno} {kw.arg}"
                for kw in node.keywords
                if kw.arg in PRIVATE_KEYS
            ]
    assert found == []
