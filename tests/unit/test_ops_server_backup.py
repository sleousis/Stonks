"""``stonks backup backup --server URL``: the running server takes the
backup through its own lake connection, so the nightly off-server backup
never stops the writers (``deploy/backup/backup.sh``).

``stonks serve`` pins the lake open, and DuckDB refuses a second process
(``tests/integration/test_ops_backup.py``: the ``in use`` case). A backup
from another process must therefore ask the server."""

from __future__ import annotations

import json
from pathlib import Path

import httpx2
import pytest
from typer.testing import CliRunner

from stonks.ops import commands
from stonks.ops.backup import BackupError
from stonks.ops.server_backup import request_server_backup
from stonks.scheduling.api_client import SchedulerApiClient

DEPLOY = Path(__file__).parents[2] / "deploy"


#: What the last fake API was sent.
client_bodies: list[dict] = []


def _api(statuses: list[str], *, result: dict | None = None, error: str | None = None):
    """A fake API: ``POST /api/backups`` queues job j1, ``GET /api/jobs/j1``
    walks ``statuses``, the result route returns ``result``."""
    calls: list[tuple[str, str]] = []
    walk = iter(statuses)
    bodies = client_bodies
    bodies.clear()

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append((request.method, request.url.path))
        if request.method == "POST" and request.url.path == "/api/backups":
            bodies.append(json.loads(request.content))
            assert request.headers["authorization"] == "Bearer tok"
            return httpx2.Response(202, json={"id": "j1", "status": "queued"})
        if request.url.path == "/api/jobs/j1":
            status = next(walk)
            return httpx2.Response(200, json={"id": "j1", "status": status, "error": error})
        if request.url.path == "/api/backups/jobs/j1/result":
            return httpx2.Response(200, json=result)
        return httpx2.Response(404, json={"title": "Not found"})

    client = SchedulerApiClient(
        "http://127.0.0.1:8000", token="tok", transport=httpx2.MockTransport(handler)
    )
    return client, calls


def test_the_server_takes_the_backup_and_the_result_names_it():
    client, calls = _api(
        ["running", "succeeded"],
        result={"backup_id": "stonks-20261205T023000Z", "pruned": ["stonks-20261120T023000Z"]},
    )
    out = request_server_backup(client, poll_seconds=0, sleep=lambda _s: None)
    assert out.backup_id == "stonks-20261205T023000Z"
    assert out.pruned == ["stonks-20261120T023000Z"]
    assert out.job_id == "j1"
    assert calls[0] == ("POST", "/api/backups")


def test_a_failed_server_backup_raises_with_the_job_error():
    client, _ = _api(["failed"], error="BackupError: disk full")
    with pytest.raises(BackupError, match="disk full"):
        request_server_backup(client, poll_seconds=0, sleep=lambda _s: None)


def test_a_server_backup_that_never_ends_times_out():
    client, _ = _api(["running"] * 10)
    ticks = iter(range(100))
    with pytest.raises(BackupError, match="still running"):
        request_server_backup(
            client,
            timeout_seconds=3,
            poll_seconds=1,
            sleep=lambda _s: None,
            monotonic=lambda: float(next(ticks)),
        )


def test_the_cli_asks_the_server_when_given_one(monkeypatch, tmp_path):
    client, calls = _api(
        ["succeeded"], result={"backup_id": "stonks-20261205T023000Z", "pruned": []}
    )
    seen: dict[str, object] = {}

    def fake_client(url: str, token: str | None) -> SchedulerApiClient:
        seen["url"], seen["token"] = url, token
        return client

    monkeypatch.setattr(commands, "_server_client", fake_client)
    monkeypatch.setattr(commands, "_settings", lambda _config: pytest.fail("no local backup"))
    monkeypatch.setenv("STONKS_API_TOKEN", "tok")
    r = CliRunner().invoke(commands.app, ["backup", "--server", "http://127.0.0.1:8000"])
    assert r.exit_code == 0, r.output
    assert "stonks-20261205T023000Z" in r.output
    assert seen == {"url": "http://127.0.0.1:8000", "token": "tok"}
    assert ("POST", "/api/backups") in calls
    # REQ-QUAL-LIFT-2: a script never stops on a missing reason.
    assert client_bodies == [{"reason": "none given (typed at the shell)"}]


def test_the_cli_fails_when_the_server_backup_fails(monkeypatch):
    client, _ = _api(["failed"], error="lake busy")
    monkeypatch.setattr(commands, "_server_client", lambda _u, _t: client)
    monkeypatch.setenv("STONKS_API_TOKEN", "tok")
    r = CliRunner().invoke(commands.app, ["backup", "--server", "http://127.0.0.1:8000"])
    assert r.exit_code == 1
    assert "lake busy" in r.output


def test_the_cli_refuses_a_server_backup_without_a_token(monkeypatch):
    monkeypatch.delenv("STONKS_API_TOKEN", raising=False)
    monkeypatch.delenv("STONKS_CLI_TOKEN", raising=False)
    r = CliRunner().invoke(commands.app, ["backup", "--server", "http://127.0.0.1:8000"])
    assert r.exit_code == 1
    assert "STONKS_CLI_TOKEN" in r.output


# ---- deploy/backup/backup.sh ---------------------------------------------------------


def _script() -> str:
    return (DEPLOY / "backup" / "backup.sh").read_text(encoding="utf-8")


def test_the_nightly_backup_asks_the_running_api_for_the_snapshot():
    """The api holds the lake, so a second process in its container cannot
    copy it: the script asks the server over loopback instead."""
    text = _script()
    assert "stonks.ops backup --server http://127.0.0.1:8000" in text


def test_a_failed_online_backup_never_stops_the_writers():
    """Stopping the api and the scheduler is only for an image too old to
    take an online backup (or ``--services-stopped``), never the answer to
    a failed one: that would cut a tick or the intraday engine short."""
    text = _script()
    fail_branch = text[text.index("if compose exec -T api $backup_cmd") :]
    fail_branch = fail_branch[: fail_branch.index("\nfi\n")]
    assert "stop_writers" not in fail_branch
    assert "exit 1" in fail_branch


def test_the_backup_job_hands_its_cancel_checkpoint_to_the_backup():
    """P49: a cancelled backup job must stop inside the backup's loops, not
    after them (the 2026-12-07 job could not be cancelled for ten hours)."""
    from stonks.app.backups import BackupService

    service = BackupService.__new__(BackupService)
    seen: dict = {}

    def run(*, cancel=None, actor=None, job_id=None, reason=None):
        seen.update(cancel=cancel, actor=actor, job_id=job_id, reason=reason)
        return "ok"

    service.run = run  # type: ignore[method-assign]

    class Ctx:
        job_id = "job-1"

        def check_cancelled(self) -> None:
            return None

    ctx = Ctx()
    assert service._handle({"actor": "user:ada", "reason": "why"}, ctx) == "ok"  # type: ignore[arg-type]
    assert seen["cancel"] == ctx.check_cancelled
    # REQ-OPS-BAK-20: the audit rows name who asked and the job.
    assert (seen["actor"], seen["job_id"], seen["reason"]) == ("user:ada", "job-1", "why")
