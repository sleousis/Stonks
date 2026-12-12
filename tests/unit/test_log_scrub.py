"""Log lines carry ids, never secrets or personal data (REQ-ACCT-TEN-8,
REQ-API-OPS-9, REQ-QUAL-PRIV-5, REQ-EXEC-X-12, REQ-BOOKS-SEC-2,
REQ-ADV-STREAM-16): the structlog processor and the stdlib filter that every
log line passes through."""

from __future__ import annotations

import json
import logging

import pytest
import structlog

from stonks import logging as stonks_logging
from stonks.core.redact import mask_account, redact
from stonks.logging import ScrubFilter, configure_logging, scrub_event


@pytest.fixture(autouse=True)
def _no_secrets_left_over():
    yield
    stonks_logging.set_log_secrets(())


def _scrub(**fields) -> dict:
    return dict(scrub_event(None, "info", {"event": "x", **fields}))


@pytest.mark.parametrize(
    "key",
    [
        "password",
        "current_password",
        "new_password",
        "token",
        "api_token",
        "csrf_token",
        "bot_token",
        "secret",
        "client_secret",
        "api_key",
        "authorization",
        "cookie",
        "email",
        "to_email",
        "recovery_codes",
        "totp",
        "review_text",
        "flow_notes",
        "review_note",
        "csv",
    ],
)
def test_sensitive_keys_are_redacted(key):
    assert _scrub(**{key: "hunter2-value"})[key] == "***"


def test_ids_counts_and_tickers_pass_through():
    fields = {
        "user_id": "u_123",
        "order_id": 42,
        "portfolio_id": "pf_default",
        "token_id": "tok_9",
        "ticker": "AAPL.US",
        "rows": 4,
        "import_id": "imp_1",
        "tokens_used": 12,
        "note": "a system note such as survivorship bias",
    }
    assert _scrub(**fields) == {"event": "x", **fields}


@pytest.mark.parametrize("key", ["account", "account_id", "account_number", "broker_account"])
def test_broker_accounts_are_never_logged_in_full(key):
    out = _scrub(**{key: "U1234567"})[key]
    assert "1234567" not in out and out.endswith("67")


@pytest.mark.parametrize(
    ("text", "leak"),
    [
        ("login failed for alice@example.com", "alice@example.com"),
        ("GET /ws/us?api_token=SECRETKEY99 refused", "SECRETKEY99"),
        ("Authorization: Bearer abcdefgh12345678", "abcdefgh12345678"),
        ("token stk_abc123_ZZZZZZZZZZZZ leaked", "ZZZZZZZZZZZZ"),
        ("order 12 on account DU1234567 refused", "DU1234567"),
        ("pay to DE89370400440532013000", "DE89370400440532013000"),
        ('{"password": "pa55word!"}', "pa55word!"),
    ],
)
def test_free_text_is_scrubbed_in_the_event_and_every_value(text, leak):
    out = _scrub(error=text, nested={"why": [text]})
    assert leak not in json.dumps(out)
    assert leak not in json.dumps(dict(scrub_event(None, "info", {"event": text})))


def test_an_isin_is_not_mistaken_for_an_account():
    assert redact("bought US0378331005") == "bought US0378331005"


def test_registered_secrets_are_redacted_anywhere():
    stonks_logging.set_log_secrets(["vendor-key-777"])
    out = _scrub(error="boom while calling https://x/feed/vendor-key-777", detail="vendor-key-777")
    assert "vendor-key-777" not in json.dumps(out)


def test_mask_account_keeps_a_hint_only():
    assert mask_account("U1234567") == "U***67"
    assert mask_account("") == ""


def test_stdlib_records_are_scrubbed_with_their_args():
    stonks_logging.set_log_secrets(["vendor-key-777"])
    record = logging.LogRecord(
        "uvicorn.error",
        logging.INFO,
        __file__,
        1,
        "%s connected with %s",
        ("bob@example.com", "wss://x?api_token=vendor-key-777"),
        None,
    )
    assert ScrubFilter().filter(record) is True
    line = record.getMessage()
    assert "bob@example.com" not in line and "vendor-key-777" not in line


def test_configure_logging_scrubs_rendered_lines(capsys):
    configure_logging(level="INFO", secrets=["vendor-key-777"])
    log = structlog.get_logger("stonks.test_scrub")
    log.info("signed_in", user_id="u_1", email="a@b.example", error="vendor-key-777")
    row = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert row["user_id"] == "u_1"
    assert row["email"] == "***" and "vendor-key-777" not in row["error"]


def test_configure_logging_filters_the_root_handlers():
    configure_logging(level="INFO")
    assert any(isinstance(f, ScrubFilter) for h in logging.getLogger().handlers for f in h.filters)


def test_the_processor_list_is_one_list_for_every_logger():
    """Cached loggers keep the list they were bound to, so a reconfigure
    must change it in place, or a logger cached earlier would skip the scrub."""
    configure_logging(level="INFO")
    first = structlog.get_config()["processors"]
    configure_logging(level="DEBUG")
    assert structlog.get_config()["processors"] is first
    assert scrub_event in first


def test_the_websocket_client_logs_no_urls():
    configure_logging(level="DEBUG")
    assert not logging.getLogger("websockets").isEnabledFor(logging.INFO)
