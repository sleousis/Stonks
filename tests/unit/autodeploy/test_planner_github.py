"""The planner's pure rules and the GitHub client (REQ-OPS-CD-1, CD-2,
CD-4, CD-5, CD-6, CD-7)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from stonks.autodeploy.github import CheckRun, ChecksClient, GitHubBusy, RemoteHead
from stonks.autodeploy.http import HttpUnavailable
from stonks.autodeploy.planner import (
    WatchState,
    is_runtime_change,
    judge_checks,
    newest_green,
    observe_head,
    quiet_over,
)
from stonks.autodeploy.system import RunResult

from .fakes import T0, FakeClock, FakeHttp, FakeShell, json_response

REQUIRED = ["test", "ui", "e2e"]
HOUR = timedelta(hours=1)


def run(
    name: str, status: str = "completed", conclusion: str | None = "success", rid: int = 1
) -> CheckRun:
    return CheckRun(name, status, conclusion, rid)


def test_judge_green_only_when_every_required_check_succeeded() -> None:
    """REQ-OPS-CD-2."""
    runs = {n: run(n) for n in REQUIRED}
    assert judge_checks(runs, REQUIRED, waited=timedelta(0), timeout=HOUR).state == "green"
    runs["e2e"] = run("e2e", "in_progress", None)
    assert judge_checks(runs, REQUIRED, waited=timedelta(0), timeout=HOUR).state == "pending"


@pytest.mark.parametrize(
    ("conclusion", "words"),
    [
        ("failure", "failed"),
        ("cancelled", "was cancelled"),
        ("timed_out", "timed out"),
        ("skipped", "failed"),
    ],
)
def test_judge_names_the_failed_check(conclusion: str, words: str) -> None:
    """REQ-OPS-CD-2: a cancelled or skipped run is not a pass."""
    runs = {n: run(n) for n in REQUIRED} | {"ui": run("ui", conclusion=conclusion)}
    verdict = judge_checks(runs, REQUIRED, waited=timedelta(0), timeout=HOUR)
    assert verdict.state == "failed" and verdict.failed_check == "ui"
    assert verdict.reason == f"check ui {words} on main"


def test_judge_times_out_a_missing_check() -> None:
    """REQ-OPS-CD-2: a renamed check never reports and the commit is skipped."""
    runs = {"test": run("test"), "ui": run("ui")}
    pending = judge_checks(runs, REQUIRED, waited=timedelta(minutes=59), timeout=HOUR)
    assert pending.state == "pending"
    failed = judge_checks(runs, REQUIRED, waited=HOUR, timeout=HOUR)
    assert (
        failed.state == "failed" and failed.reason == "check e2e never reported within 60 minutes"
    )


@pytest.mark.parametrize(
    ("paths", "runtime"),
    [
        (["docs/deploy.md"], False),
        (["README.md", "CONTRIBUTING.md"], False),
        ([".github/workflows/ci.yml"], False),
        (["docs/api/openapi.json"], False),
        (["src/stonks/app/jobs.py"], True),
        (["src/stonks/assistant/prompts/system.md"], True),
        (["tests/unit/test_x.md"], True),
        (["web/src/app/app.ts"], True),
        (["pyproject.toml"], True),
        (["uv.lock"], True),
        (["config/default.toml"], True),
        (["./docs/x.md", "deploy/pc/run-app.ps1"], True),
        ([], False),
    ],
)
def test_runtime_change_filter(paths: list[str], runtime: bool) -> None:
    """REQ-OPS-CD-6."""
    assert is_runtime_change(paths) is runtime


def test_observe_head_supersedes_older_pending_heads() -> None:
    """REQ-OPS-CD-4."""
    state = WatchState()
    assert observe_head(state, "a", T0, running="r") == []
    assert observe_head(state, "a", T0 + timedelta(seconds=30), running="r") == []
    assert state.head_seen_at == T0
    assert observe_head(state, "b", T0 + timedelta(seconds=60), running="r") == ["a"]
    assert state.pending == ["b"]
    assert not quiet_over(state, T0 + timedelta(seconds=179), 120)
    assert quiet_over(state, T0 + timedelta(seconds=180), 120)
    # Back to the running release: nothing to do.
    assert observe_head(state, "r", T0 + timedelta(seconds=200), running="r") == []
    assert state.pending == []


def test_deploy_now_skips_the_quiet_period() -> None:
    """REQ-OPS-CD-11."""
    state = WatchState(head="a", head_seen_at=T0, pending=["a"], deploy_now=True)
    assert quiet_over(state, T0, 120)


def test_newest_green_picks_the_first_green() -> None:
    """REQ-OPS-CD-5."""
    runs_green = {n: run(n) for n in REQUIRED}
    green = judge_checks(runs_green, REQUIRED, waited=timedelta(0), timeout=HOUR)
    red = judge_checks(
        {"test": run("test", conclusion="failure")}, REQUIRED, waited=timedelta(0), timeout=HOUR
    )
    assert newest_green([("c", red), ("b", green), ("a", green)]) == "b"
    assert newest_green([("c", red)]) is None


def test_remote_head_reads_ls_remote() -> None:
    """REQ-OPS-CD-1: no API, no token, no inbound port."""
    shell = FakeShell()
    shell.on(lambda a: a[:2] == ["git", "ls-remote"], RunResult(0, "abc123\trefs/heads/main\n"))
    assert RemoteHead(shell, "https://github.com/o/r.git").head() == "abc123"
    failing = FakeShell()
    failing.on(lambda a: True, RunResult(128, "", "Could not resolve host"))
    with pytest.raises(HttpUnavailable):
        RemoteHead(failing, "https://github.com/o/r.git").head()


def _client(http: FakeHttp, clock: FakeClock, token: str | None = None) -> ChecksClient:
    return ChecksClient(
        http=http, clock=clock, repo="o/r", api="https://api.github.test", token=token
    )


def test_checks_client_uses_etags_and_newest_rerun() -> None:
    """REQ-OPS-CD-7: a 304 reuses the last answer and costs no rate limit."""
    clock = FakeClock()
    http = FakeHttp()
    body = {
        "check_runs": [
            {"id": 1, "name": "test", "status": "completed", "conclusion": "failure"},
            {"id": 2, "name": "test", "status": "completed", "conclusion": "success"},
        ]
    }
    http.on(
        "GET",
        "https://api.github.test/repos/o/r/commits/s1/check-runs",
        json_response(200, body, {"ETag": '"e1"'}),
    )
    client = _client(http, clock, token="ro-token")
    assert client.runs("s1")["test"].state == "success"
    assert http.requests[0]["headers"]["Authorization"] == "Bearer ro-token"
    http.on(
        "GET", "https://api.github.test/repos/o/r/commits/s1/check-runs", json_response(304, None)
    )
    assert client.runs("s1")["test"].state == "success"
    assert http.requests[1]["headers"]["If-None-Match"] == '"e1"'


def test_checks_client_waits_for_the_rate_limit_reset() -> None:
    """REQ-OPS-CD-7."""
    clock = FakeClock()
    http = FakeHttp()
    reset = int((T0 + timedelta(minutes=20)).timestamp())
    http.on(
        "GET",
        "https://api.github.test/",
        json_response(403, {}, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)}),
    )
    client = _client(http, clock)
    with pytest.raises(GitHubBusy) as first:
        client.runs("s1")
    assert first.value.retry_at == T0 + timedelta(minutes=20)
    with pytest.raises(GitHubBusy):
        client.runs("s1")
    assert len(http.requests) == 1  # no call before the reset


def test_checks_client_backs_off_on_outages() -> None:
    """REQ-OPS-CD-7: 1 minute, then 2, doubling to 30."""
    clock = FakeClock()
    http = FakeHttp()
    http.on("GET", "https://api.github.test/", HttpUnavailable("timeout"))
    client = _client(http, clock)
    delays = []
    for _ in range(7):
        with pytest.raises(GitHubBusy) as busy:
            client.runs("s1")
        delays.append((busy.value.retry_at - clock.now()).total_seconds())
        clock.t = busy.value.retry_at
    assert delays == [60, 120, 240, 480, 960, 1800, 1800]
