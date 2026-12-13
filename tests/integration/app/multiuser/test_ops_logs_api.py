"""``GET /api/ops/logs`` (REQ-OPS-OBS-8) and the caller's own
``X-Request-ID`` on the answer and the log line (REQ-API-CORE-5)."""

from __future__ import annotations

import pytest

from stonks.log_buffer import LOG_BUFFER
from stonks.logging import configure_logging, get_logger
from tests.integration.app.stepup import allow_step_up

URL = "/api/ops/logs"


@pytest.fixture(autouse=True)
def fresh_log():
    configure_logging()
    LOG_BUFFER.clear()


def test_only_admins_with_a_browser_session_read_the_log(app, client, people):
    assert client.get(URL).status_code == 401
    for name in ("alice", "vic", "ada"):  # an API token never does
        assert client.get(URL, headers=people[name]["headers"]).status_code == 403
    allow_step_up(app)
    for name in ("alice", "vic"):
        assert client.get(URL, headers=people[name]["headers"]).status_code == 403
    assert client.get(URL, headers=people["ada"]["headers"]).status_code == 200


def test_filters_and_redaction_over_the_api(app, client, people):
    allow_step_up(app)
    ada = people["ada"]["headers"]
    log = get_logger("stonks.test")
    log.info("started", run_id="run_a")
    log.error("failed", run_id="run_a", note="eve@example.com token=abcdefgh")
    log.error("failed", run_id="run_b")
    body = client.get(URL, params={"run_id": "run_a", "level": "error"}, headers=ada).json()
    [line] = body["lines"]
    assert line["run_id"] == "run_a" and line["level"] == "error"
    assert line["fields"]["note"] == "*** token=***"
    assert client.get(URL, params={"limit": 501}, headers=ada).status_code == 422
    assert client.get(URL, params={"level": "loud"}, headers=ada).status_code == 422


def test_a_signed_in_callers_request_id_is_reused(app, client, people):
    allow_step_up(app)
    ada = people["ada"]["headers"]
    got = client.get("/api/ops/retention", headers={**ada, "X-Request-ID": "mcp_0123456789ab"})
    assert got.headers["x-request-id"] == "mcp_0123456789ab"
    lines = client.get(URL, params={"run_id": "mcp_0123456789ab"}, headers=ada).json()["lines"]
    assert [(x["event"], x["fields"]["path"]) for x in lines] == [
        ("api.request", "/api/ops/retention")
    ]


@pytest.mark.parametrize("sent", ["short", "a" * 65, "has space in it", "eve@example.com"])
def test_a_malformed_request_id_is_replaced(client, people, sent):
    got = client.get(
        "/api/ops/retention", headers={**people["ada"]["headers"], "X-Request-ID": sent}
    )
    assert got.headers["x-request-id"] != sent
    assert len(got.headers["x-request-id"]) == 12


def test_a_stranger_cannot_choose_the_request_id(client):
    for headers in ({}, {"Authorization": "Bearer stk_nope_nope"}):
        got = client.get("/api/ops/retention", headers={**headers, "X-Request-ID": "forged-id-1"})
        assert got.status_code == 401
        assert got.headers["x-request-id"] not in ("", "forged-id-1")
    assert client.get("/api/health", headers={"X-Request-ID": "forged-id-1"}).headers[
        "x-request-id"
    ] != ("forged-id-1")
