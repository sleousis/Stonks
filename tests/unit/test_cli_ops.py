"""``stonks ops``: the shell asks the running app to restart, waits for the
drain and for the app to come back (REQ-OPS-CD-42, CD-55)."""

from __future__ import annotations

import json
from typing import Any

import httpx2
import pytest
from typer.testing import CliRunner

import stonks.cli_ops as cli_ops
from stonks.cli import app
from stonks.scheduling.api_client import SchedulerApiClient

runner = CliRunner()


def _view(state: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": "d1",
        "state": state,
        "origin": "cli",
        "reason": "new disk",
        "started_at": "2026-12-13T10:00:00Z",
        "deadline_at": "2026-12-13T10:10:00Z",
        "expires_at": "2026-12-13T10:15:00Z",
        "items": [],
        "blockers": [],
        "force": False,
        **extra,
    }


_BUSY = {"participant": "jobs", "kind": "lab_run", "label": "lab run Momentum", "state": "busy"}


class FakeApp:
    def __init__(self) -> None:
        self.seen: list[tuple[str, str, Any]] = []
        self.start: httpx2.Response = httpx2.Response(200, json=_view("draining", items=[_BUSY]))
        #: One answer per GET of the drain; ``None`` is an app that is away.
        self.states: list[dict[str, Any] | None] = []
        self.report: dict[str, Any] = {"drain_id": "d1", "complete": True, "items": []}

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content) if request.content else None
        self.seen.append((request.method, request.url.path, body))
        if request.url.path.endswith("/resume-report"):
            return httpx2.Response(200, json=self.report)
        if request.url.path.endswith("/cancel"):
            return httpx2.Response(200, json=_view("cancelled"))
        if request.method == "POST":
            return self.start
        if not self.states:
            return httpx2.Response(204)
        view = self.states.pop(0)
        if view is None:
            raise httpx2.ConnectError("refused")
        return httpx2.Response(200, json=view)


@pytest.fixture
def fake(monkeypatch) -> FakeApp:
    fake = FakeApp()
    monkeypatch.setenv("STONKS_CLI_TOKEN", "admin-token")
    monkeypatch.setattr(
        cli_ops,
        "_connect",
        lambda url, token: SchedulerApiClient(
            url, token=token, transport=httpx2.MockTransport(fake)
        ),
    )
    monkeypatch.setattr(cli_ops, "_sleep", lambda _s: None)
    return fake


def test_restart_waits_for_the_work_and_for_the_app_to_come_back(fake):
    fake.states = [
        _view("draining", items=[_BUSY]),
        _view("exiting"),
        None,
        None,
        _view("exited"),
    ]
    fake.report["items"] = [
        {"kind": "ingest", "label": "prices", "paused_as": "parked", "outcome": "resumed"}
    ]
    result = runner.invoke(
        app, ["ops", "restart", "--reason", "new disk", "--deadline", "20", "--checkpoint-jobs"]
    )
    assert result.exit_code == 0, result.output
    assert fake.seen[0] == (
        "POST",
        "/api/ops/drain",
        {
            "origin": "cli",
            "reason": "new disk",
            "exit_when_drained": True,
            "deadline_s": 1200,
            "long_jobs": "checkpoint",
        },
    )
    assert result.output.count("waiting for: lab run Momentum") == 1
    assert "the app is back" in result.output
    assert "resumed: prices" in result.output


def test_the_app_picks_the_deadline_when_none_is_given(fake):
    fake.states = [_view("exited")]
    assert runner.invoke(app, ["ops", "restart", "--reason", "x"]).exit_code == 0
    assert "deadline_s" not in fake.seen[0][2]


@pytest.mark.parametrize("state", ["expired", "cancelled"])
def test_a_deferred_restart_says_why_and_fails(fake, state):
    fake.states = [_view(state, blockers=[{"kind": "job", "label": "lab run Momentum is running"}])]
    result = runner.invoke(app, ["ops", "restart", "--reason", "x"])
    assert result.exit_code == 1
    assert "not restarted" in result.output
    assert "lab run Momentum is running" in result.output


def test_a_refused_restart_exits_2(fake):
    fake.start = httpx2.Response(409, json={"title": "Conflict", "detail": "the tick runs"})
    result = runner.invoke(app, ["ops", "restart", "--reason", "x"])
    assert result.exit_code == 2
    assert "the tick runs" in result.output


def test_an_app_that_stays_away_fails(fake):
    fake.states = [_view("exiting"), *[None] * 1000]
    result = runner.invoke(app, ["ops", "restart", "--reason", "x"])
    assert result.exit_code == 1
    assert "did not come back" in result.output


def test_restart_needs_a_reason_and_offers_no_force(fake):
    assert runner.invoke(app, ["ops", "restart"]).exit_code == 2
    assert runner.invoke(app, ["ops", "restart", "--reason", "x", "--force"]).exit_code == 2
    assert fake.seen == []


def test_drain_prepares_for_a_stop_by_hand(fake):
    fake.states = [_view("drained")]
    result = runner.invoke(app, ["ops", "drain", "--reason", "upgrade"])
    assert result.exit_code == 0, result.output
    assert fake.seen[0][2]["exit_when_drained"] is False
    assert "stop the app before 2026-12-13T10:15:00Z" in result.output


def test_status_and_cancel(fake):
    assert "no restart yet" in runner.invoke(app, ["ops", "status"]).output
    fake.states = [_view("draining", items=[_BUSY])]
    assert "lab run Momentum" in runner.invoke(app, ["ops", "status"]).output
    result = runner.invoke(app, ["ops", "cancel", "--reason", "not now"])
    assert "cancelled" in result.output
    assert fake.seen[-1] == ("POST", "/api/ops/drain/cancel", {"reason": "not now"})


def test_without_a_token_it_says_which_one(fake, monkeypatch):
    monkeypatch.delenv("STONKS_CLI_TOKEN")
    monkeypatch.delenv("STONKS_API_TOKEN", raising=False)
    result = runner.invoke(app, ["ops", "status"])
    assert result.exit_code == 2
    assert "STONKS_CLI_TOKEN" in result.output


@pytest.mark.parametrize("command", ["drain", "restart"])
def test_an_override_reason_goes_to_the_app(fake, command):
    """REQ-OPS-DEP-17: past an approved ticket or the engine only with a
    reason, which the app puts in the audit log."""
    fake.states = [_view("drained" if command == "drain" else "exited")]
    args = ["ops", command, "--reason", "deploy v2", "--override-reason", "broker is down anyway"]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert fake.seen[0][2]["override_reason"] == "broker is down anyway"


def test_no_override_is_sent_unless_asked(fake):
    fake.states = [_view("drained")]
    assert runner.invoke(app, ["ops", "drain", "--reason", "x"]).exit_code == 0
    assert "override_reason" not in fake.seen[0][2]
