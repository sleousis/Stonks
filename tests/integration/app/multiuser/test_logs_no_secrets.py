"""One capture over the flows that handle secrets: sign-in, a failed sign-in,
a token create, a password change, a manual order, a CSV statement import and
a vendor stream with its key. No log line carries an email, a password, a
token, a recovery code, the second factor's secret, CSV contents or the
vendor key (REQ-ACCT-TEN-8, REQ-API-OPS-9, REQ-QUAL-PRIV-5, REQ-EXEC-X-12,
REQ-BOOKS-SEC-2, REQ-ADV-STREAM-16, REQ-UX-SEC-2)."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

import pytest
from structlog.testing import capture_logs

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.app.manual_orders import ManualOrdersService
from stonks.logging import ScrubFilter, privacy_processors
from stonks.store.state import SqliteState
from stonks.streaming.recorder import StreamRecorder
from stonks.streaming.runner import StreamRunner
from stonks.streaming.sources.eodhd_ws import EodhdStreamSource
from tests.fakes.eodhd_ws import FakeEodhdServer
from tests.integration.app.multiuser.test_statement_imports_api import CSV, MAPPING
from tests.integration.app.test_api_auth import _sign_in
from tests.integration.auth.helpers import PASSWORD, add_user
from tests.integration.test_stream_runner import TRADES, cfg, run_in_thread, stop_after_trades

NOW = datetime(2026, 4, 2, 15, 0, tzinfo=UTC)
EMAIL = "carol.private@example.com"
NEW_PASSWORD = "a brand new passphrase 42"
STREAM_KEY = "streamkey-SECRET-9f3a"


@pytest.fixture(autouse=True)
def _clock(app):
    services = app.state.services
    services.manual_orders = ManualOrdersService(services.context, clock=lambda: NOW)


@pytest.fixture
def captured(caplog):
    """Every structlog event through the privacy processors the app runs,
    and every standard library record through the filter on its handlers."""
    caplog.set_level(logging.DEBUG)
    caplog.handler.addFilter(ScrubFilter())
    with capture_logs(processors=privacy_processors()) as events:
        yield events, caplog


def _book(settings, user_id: str) -> str:
    with SqliteState(settings.state.path) as state:
        return (
            PortfolioRepository(state)
            .create(
                Scope(user_id=user_id, role=Role.TRADER),
                name="Book",
                kind="simulated",
                initial_cash=10_000.0,
            )
            .id
        )


def test_no_log_line_carries_a_secret_or_personal_data(
    client, people, settings, captured, tmp_path
):
    events, caplog = captured
    add_user(settings.state.path, EMAIL)

    # a failed sign-in, then a full one with the second factor
    bad = client.post("/api/auth/login", json={"email": EMAIL, "password": "wrong-pass-123"})
    assert bad.status_code == 401
    s = _sign_in(client, EMAIL)

    # a personal token
    made = client.post(
        "/api/auth/tokens", json={"name": "script", "scopes": ["read"]}, headers=s["csrf"]
    )
    assert made.status_code == 201, made.text
    token = made.json()["token"]

    # a password change (the enrolment just checked the second factor)
    changed = client.post(
        "/api/auth/password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=s["csrf"],
    )
    assert changed.status_code == 204, changed.text

    # a manual order and a CSV statement import by another trader
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    order = client.post(
        "/api/orders/manual",
        json={
            "portfolio_id": pid,
            "ticker": "UP.US",
            "side": "buy",
            "quantity": 5,
            "reason": "private reasoning text",
            "client_id": "a1",
        },
        headers=alice["headers"],
    )
    assert order.status_code == 200, order.text
    imported = client.post(
        "/api/statement-imports",
        json={
            "content": CSV,
            "mapping": MAPPING,
            "filename": "jan.csv",
            "new_portfolio": "Old broker",
        },
        headers=alice["headers"],
    )
    assert imported.status_code == 201, imported.text

    # a vendor stream with its key, recorded to disk
    with FakeEodhdServer({"us": TRADES}, api_key=STREAM_KEY) as server:
        src = EodhdStreamSource(server.api_key, url=server.url, heartbeat_seconds=0.05)
        box: list[StreamRunner] = []
        runner = StreamRunner(
            src,
            cfg(backfill=False),
            recorder=StreamRecorder(tmp_path / "streams"),
            subscribers=[stop_after_trades(box, len(TRADES))],
        )
        box.append(runner)
        t = run_in_thread(runner)
        t.join(20)
        assert not t.is_alive()

    lines = [json.dumps(e, default=str) for e in events]
    lines += [r.getMessage() for r in caplog.records]
    text = "\n".join(lines)
    names = {e["event"] for e in events}
    assert {"manual_order.placed", "statement_imports.committed", "stream.connected"} <= names
    # orders carry ids and the portfolio (REQ-EXEC-X-12)
    placed = next(e for e in events if e["event"] == "manual_order.placed")
    assert placed["portfolio_id"] == pid
    forbidden = {
        "email": EMAIL,
        "password": PASSWORD,
        "new password": NEW_PASSWORD,
        "token": token,
        "token secret": token.rsplit("_", 1)[-1],
        "totp secret": s["secret"],
        "recovery code": s["codes"][0],
        "order reason": "private reasoning text",
        "csv row": "2026-01-05,BUY,AAPL",
        "stream key": STREAM_KEY,
    }
    leaks = {name for name, value in forbidden.items() if value in text}
    assert not leaks, f"log lines carry {sorted(leaks)}"

    recorded = b"".join(p.read_bytes() for p in (tmp_path / "streams").rglob("*") if p.is_file())
    assert recorded, "the stream recorded nothing"
    assert STREAM_KEY.encode() not in recorded
    status = json.dumps(runner.health.__dict__, default=str)
    assert STREAM_KEY not in status
