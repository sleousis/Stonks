"""The ``api`` backend and its client over a mock transport (no network)."""

from __future__ import annotations

import json
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import httpx2
import pytest

from stonks.config import Settings
from stonks.notify import Notification, Notifier
from stonks.scheduling.api_backend import ApiExecutor, JobWaitTimeoutError, tick_job_outcome
from stonks.scheduling.api_client import (
    SchedulerApiClient,
    SchedulerApiError,
    SchedulerApiUnavailableError,
)
from stonks.scheduling.backends import BackendConfigError, build_executor
from stonks.scheduling.config import SchedulerConfig, resolve_backend
from stonks.scheduling.jobs import JobLeftRunning, JobSpec, RunContext
from stonks.scheduling.local import LocalExecutor
from stonks.scheduling.triggers import Fire, SessionTrigger

TOKEN = "tok-secret-123"


class Recorder(Notifier):
    def __init__(self) -> None:
        self.sent: list[Notification] = []

    def _send(self, n: Notification) -> None:
        self.sent.append(n)


class FakeApi:
    """Routes the scheduler uses, with scripted job progress."""

    def __init__(
        self,
        job_statuses=("queued", "running", "succeeded"),
        error=None,
        result=None,
        error_detail=None,
    ):
        self.requests: list[tuple[str, str, dict | None]] = []
        self._statuses = list(job_statuses)
        self._error = error
        self._error_detail = error_detail
        self._result = result or {}
        self.health = {"healthy": True, "checked_at": "2026-09-25T21:00:00+00:00", "checks": []}

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content) if request.content else None
        path = request.url.path
        self.requests.append((request.method, path, body))
        assert request.headers.get("authorization") == f"Bearer {TOKEN}"
        if request.method == "POST" and path in ("/api/ticks", "/api/ingest/runs"):
            return httpx2.Response(202, json={"id": "job_1", "status": "queued"})
        if path == "/api/jobs/job_1":
            status = self._statuses.pop(0) if len(self._statuses) > 1 else self._statuses[0]
            return httpx2.Response(
                200,
                json={
                    "id": "job_1",
                    "status": status,
                    "error": self._error,
                    "error_detail": self._error_detail,
                    "result": self._result or None,
                },
            )
        if path.endswith("/jobs/job_1/result"):
            return httpx2.Response(200, json=self._result)
        if request.method == "POST" and path == "/api/health/run":
            return httpx2.Response(200, json=self.health)
        return httpx2.Response(404, json={"title": "Not Found", "detail": path})


def _executor(api: FakeApi, **kw) -> tuple[ApiExecutor, list[float]]:
    sleeps: list[float] = []
    client = SchedulerApiClient(
        "http://127.0.0.1:8000", token=TOKEN, transport=httpx2.MockTransport(api.handler)
    )
    return ApiExecutor(client, poll_seconds=1.5, sleep=sleeps.append, **kw), sleeps


def _ctx(ex, action: str, as_of: date, **params) -> tuple[RunContext, Recorder]:
    notifier = Recorder()
    at = datetime(as_of.year, as_of.month, as_of.day, 21, tzinfo=UTC)
    ctx = RunContext(
        spec=JobSpec(action, action, SessionTrigger("XNYS"), params=params),
        fire=Fire(at, as_of, as_of.isoformat()),
        run_id="srun_x",
        now=at,
        settings=Settings(production={"universe": ["AAPL.US"]}),
        notifier=notifier,
        executor=ex,
    )
    return ctx, notifier


FRIDAY = date(2026, 9, 25)


@pytest.fixture(autouse=True)
def _own_cwd(tmp_path, monkeypatch):
    """The default state path is relative: keep it in the test's folder."""
    monkeypatch.chdir(tmp_path)


# ---- client ---------------------------------------------------------------------------


def test_client_refuses_token_over_plain_http_to_remote_host():
    with pytest.raises(ValueError, match="plain http"):
        SchedulerApiClient("http://api:8000", token=TOKEN)
    SchedulerApiClient("http://api:8000", token=TOKEN, trusted_hosts=["api"]).close()
    SchedulerApiClient("https://stonks.example", token=TOKEN).close()
    SchedulerApiClient("http://localhost:8000", token=TOKEN).close()


def test_each_call_carries_its_own_request_id():
    # REQ-API-CORE-5: the API logs its line under the same id
    sent = []

    def handler(request):
        sent.append(request.headers["x-request-id"])
        return httpx2.Response(200, json={})

    client = SchedulerApiClient(
        "http://127.0.0.1:8000", token=TOKEN, transport=httpx2.MockTransport(handler)
    )
    client.get("/api/jobs/x")
    client.get("/api/jobs/x")
    assert len(set(sent)) == 2 and all(i.startswith("sched_") for i in sent)


def test_client_errors_are_typed_and_redacted():
    def handler(request):
        return httpx2.Response(401, json={"title": "Unauthorized", "detail": f"bad {TOKEN}"})

    client = SchedulerApiClient(
        "http://127.0.0.1:8000", token=TOKEN, transport=httpx2.MockTransport(handler)
    )
    with pytest.raises(SchedulerApiError) as err:
        client.get("/api/jobs/x")
    assert err.value.status == 401 and TOKEN not in str(err.value)

    def down(request):
        raise httpx2.ConnectError("refused")

    client = SchedulerApiClient(
        "http://127.0.0.1:8000", token=TOKEN, transport=httpx2.MockTransport(down)
    )
    with pytest.raises(SchedulerApiUnavailableError):
        client.get("/api/jobs/x")
    assert TOKEN not in repr(client)


def test_post_needs_a_token():
    client = SchedulerApiClient("http://127.0.0.1:8000", token=None)
    with pytest.raises(SchedulerApiError, match="STONKS_API_TOKEN"):
        client.post("/api/ticks", {})


# ---- backend selection ------------------------------------------------------------------


def test_backend_resolution():
    cfg = SchedulerConfig()
    assert resolve_backend(cfg, {}) == "local"
    assert resolve_backend(cfg, {"STONKS_API_URL": "http://127.0.0.1:8000"}) == "api"
    assert resolve_backend(SchedulerConfig(api_url="http://127.0.0.1:8000"), {}) == "api"
    assert resolve_backend(SchedulerConfig(backend="local", api_url="http://x"), {}) == "local"
    assert isinstance(build_executor(cfg, {}), LocalExecutor)
    ex = build_executor(cfg, {"STONKS_API_URL": "http://127.0.0.1:8000", "STONKS_API_TOKEN": TOKEN})
    assert isinstance(ex, ApiExecutor)
    ex.close()
    with pytest.raises(BackendConfigError, match="inside `stonks serve`"):
        build_executor(SchedulerConfig(backend="in_process"), {})
    with pytest.raises(BackendConfigError, match="STONKS_API_URL"):
        build_executor(SchedulerConfig(backend="api"), {})


def test_trusted_hosts_can_come_from_the_environment():
    env = {"STONKS_API_URL": "http://api:8000", "STONKS_API_TOKEN": TOKEN}
    with pytest.raises(ValueError, match="plain http"):
        build_executor(SchedulerConfig(), env)
    ex = build_executor(SchedulerConfig(), {**env, "STONKS_API_TRUSTED_HOSTS": "api, other"})
    assert isinstance(ex, ApiExecutor)
    ex.close()


def test_compose_runs_the_scheduler_loop_against_the_api():
    from pathlib import Path

    import yaml

    compose = yaml.safe_load(
        (Path(__file__).parents[2] / "deploy" / "compose.yaml").read_text(encoding="utf-8")
    )
    scheduler = compose["services"]["scheduler"]
    assert scheduler["command"][-1] == "run"
    env = scheduler["environment"]
    assert env["STONKS_API_URL"] == "http://api:8000"
    assert env["STONKS_API_TRUSTED_HOSTS"] == "api"
    assert env["STONKS_DATA_DIR"] == "/data"


def _seconds(value: str) -> int:
    units = {"s": 1, "m": 60, "h": 3600}
    return int(value[:-1]) * units[value[-1]]


def test_compose_lets_a_running_tick_finish_before_the_api_is_killed():
    """A tick is never interrupted mid-way (``JobRunner.shutdown``), so the
    api container must wait at least as long as the scheduler waits for it,
    not Docker's default 10 s."""
    from pathlib import Path

    import yaml

    compose = yaml.safe_load(
        (Path(__file__).parents[2] / "deploy" / "compose.yaml").read_text(encoding="utf-8")
    )
    api = _seconds(compose["services"]["api"]["stop_grace_period"])
    scheduler = _seconds(compose["services"]["scheduler"]["stop_grace_period"])
    assert api >= 5 * 60 and api >= scheduler


# ---- actions ----------------------------------------------------------------------------


def test_tick_posts_the_fire_date_and_waits_for_the_job():
    api = FakeApi(
        result={"tick_id": "tick_2026-09-25_x", "status": "ok", "orders_placed": 2, "fills": 2}
    )
    ex, sleeps = _executor(api)
    ctx, notifier = _ctx(ex, "tick", FRIDAY)
    out = ex.execute(ctx)
    assert out.status == "succeeded" and out.detail["tick_id"] == "tick_2026-09-25_x"
    method, path, body = api.requests[0]
    assert (method, path) == ("POST", "/api/ticks")
    # the configured universe: a full tick, not a scoped one (TO-04)
    assert body == {
        "as_of": "2026-09-25",
        "tickers": ["AAPL.US"],
        "scoped": False,
        # buys need the bar of the session that closed by the fire (TO-10)
        "bars_due_at": "2026-09-25T21:00:00+00:00",
        "dry_run": False,
        "reason": "scheduled job tick",
    }
    assert sleeps == [1.5, 1.5]  # queued, running, then succeeded
    assert api.requests[-1][1] == "/api/ticks/jobs/job_1/result"


def test_a_tick_job_with_its_own_tickers_is_scoped():
    """TO-04: a job's ``params.tickers`` (the crypto tick) must leave other
    holdings alone."""
    api = FakeApi(result={"tick_id": "t", "status": "ok", "orders_placed": 0, "fills": 0})
    ex, _ = _executor(api)
    ctx, _ = _ctx(ex, "tick", FRIDAY, tickers=["BTC-USD.CC"])
    ex.execute(ctx)
    body = api.requests[0][2]
    assert body["tickers"] == ["BTC-USD.CC"] and body["scoped"] is True


def test_ingest_posts_the_lookback_window():
    api = FakeApi(
        job_statuses=("succeeded",),
        result={"run_id": 7, "status": "ok", "tickers_ok": 1, "tickers_failed": 0},
    )
    ex, _ = _executor(api)
    ctx, _ = _ctx(ex, "ingest_prices", FRIDAY, lookback_days=3, source="yahoo")
    out = ex.execute(ctx)
    assert out.status == "succeeded" and out.detail["ingest_run_id"] == 7
    assert api.requests[0][2] == {
        "kind": "prices",
        "source": "yahoo",
        "tickers": ["AAPL.US"],
        "since": "2026-09-22",
        "until": "2026-09-25",
        "reason": "scheduled job ingest_prices",
    }


def test_ingest_metadata_posts_a_metadata_run():
    api = FakeApi(
        job_statuses=("succeeded",),
        result={"run_id": 8, "status": "ok", "tickers_ok": 1, "tickers_failed": 0},
    )
    ex, _ = _executor(api)
    ctx, _ = _ctx(ex, "ingest_metadata", FRIDAY, source="yahoo")
    out = ex.execute(ctx)
    assert out.status == "succeeded" and out.detail["ingest_run_id"] == 8
    assert api.requests[0][:2] == ("POST", "/api/ingest/runs")
    assert api.requests[0][2] == {
        "kind": "metadata",
        "source": "yahoo",
        "tickers": ["AAPL.US"],
        "parts": ["profile", "dividends", "splits"],
        "reason": "scheduled job ingest_metadata",
    }


def test_ingest_borrow_posts_a_borrow_run_when_a_gateway_is_set():
    api = FakeApi(
        job_statuses=("succeeded",),
        result={"run_id": 9, "status": "ok", "tickers_ok": 1, "tickers_failed": 0},
    )
    ex, _ = _executor(api)
    ctx, _ = _ctx(ex, "ingest_borrow", FRIDAY, markets=["usa"])
    gateways = {"paper": {"host": "127.0.0.1", "port": 4002, "mode": "paper"}}
    settings = Settings(brokers={"ibkr": {"gateways": gateways}})
    ctx = RunContext(**{**ctx.__dict__, "settings": settings})
    out = ex.execute(ctx)
    assert out.status == "succeeded" and out.detail["ingest_run_id"] == 9
    assert api.requests[0][:2] == ("POST", "/api/ingest/runs")
    assert api.requests[0][2] == {
        "kind": "borrow",
        "markets": ["usa"],
        "reason": "scheduled job ingest_borrow",
    }


@pytest.mark.parametrize(
    ("job", "path"),
    [
        ("ingest_prices", "/api/ingest/runs"),
        ("ingest_metadata", "/api/ingest/runs"),
        ("ingest_borrow", "/api/ingest/runs"),
        ("ingest_fx", "/api/ingest/runs"),
        ("estimates_refresh", "/api/ingest/runs"),
        ("backup", "/api/backups"),
        ("retention", "/api/ops/retention"),
        ("backfill_topup", "/api/ingest/backfill/topup"),
    ],
)
def test_a_scheduled_data_change_says_why(monkeypatch, job, path):
    """The scheduler may sign in with an admin's own token, and the API
    refuses a person's data change without a reason (REQ-QUAL-LIFT-2)."""
    ex, _ = _executor(FakeApi())
    ctx, _ = _ctx(ex, job, FRIDAY)
    if job == "ingest_borrow":
        gateways = {"paper": {"host": "127.0.0.1", "port": 4002, "mode": "paper"}}
        settings = Settings(brokers={"ibkr": {"gateways": gateways}})
        ctx = RunContext(**{**ctx.__dict__, "settings": settings})
    if job == "estimates_refresh":  # the free plan serves no estimates
        settings = Settings(ensure={"plans": {"eodhd": "all_in_one"}})
        ctx = RunContext(**{**ctx.__dict__, "settings": settings})
    sent: dict[str, dict] = {}

    class Sent(Exception):
        pass

    def post(to, body):
        sent[to] = body
        raise Sent

    monkeypatch.setattr(ex.client, "post", post)
    with suppress(Sent):
        ex.execute(ctx)
    assert sent[path]["reason"] == f"scheduled job {job}"


def test_closed_day_makes_no_request():
    api = FakeApi()
    ex, _ = _executor(api)
    ctx, _ = _ctx(ex, "tick", date(2026, 11, 26))  # Thanksgiving
    assert ex.execute(ctx).detail["reason"] == "market_closed"
    assert api.requests == []


def test_failed_tick_job_was_alerted_by_the_tick():
    api = FakeApi(job_statuses=("failed",), error="RuntimeError: broker down")
    ex, _ = _executor(api)
    out = ex.execute(_ctx(ex, "tick", FRIDAY)[0])
    assert out.status == "failed" and out.alerted


def test_a_crashed_tick_job_is_classified_by_its_raw_error():
    """The plain job error hides the exception; the scheduler, an admin
    caller, reads the raw detail (a PreTickError never alerted)."""
    api = FakeApi(
        job_statuses=("failed",),
        error="The job stopped because of a problem on our side.",
        error_detail="PreTickError: database is locked",
    )
    ex, _ = _executor(api)
    out = ex.execute(_ctx(ex, "tick", FRIDAY)[0])
    assert out.status == "failed" and not out.alerted
    assert out.detail["error"] == "PreTickError: database is locked"


def test_tick_outcome_classification():
    backdated = "ConflictError: refusing to trade as_of 2026-09-24: the portfolio already has..."
    assert tick_job_outcome("failed", backdated, None, "j").status == "skipped"
    rejected = tick_job_outcome("failed", "ValidationError: universe is empty", None, "j")
    assert rejected.status == "failed" and not rejected.alerted


def test_health_unhealthy_alerts_here():
    api = FakeApi()
    api.health = {
        "healthy": False,
        "checked_at": "2026-09-25T21:00:00+00:00",
        "checks": [{"name": "freshness:AAPL.US", "ok": False, "detail": "stale"}],
    }
    ex, _ = _executor(api)
    ctx, notifier = _ctx(ex, "health", FRIDAY)
    out = ex.execute(ctx)
    assert out.status == "failed" and out.alerted
    assert out.detail["failed_checks"] == ["freshness:AAPL.US"]
    assert len(notifier.sent) == 1
    # the scheduled job syncs the operational halt: the POST route, never the GET
    assert api.requests[0][:2] == ("POST", "/api/health/run")


def test_health_warning_never_fails_the_job_or_alerts():
    api = FakeApi()
    api.health = {
        "healthy": True,
        "checked_at": "2026-09-25T21:00:00+00:00",
        "checks": [
            {"name": "stuck_ticks", "ok": True, "detail": "none"},
            {"name": "signup_email", "ok": False, "detail": "no smtp", "warning": True},
        ],
    }
    ex, _ = _executor(api)
    ctx, notifier = _ctx(ex, "health", FRIDAY)
    out = ex.execute(ctx)
    assert out.status == "succeeded"
    assert notifier.sent == []


def test_health_alert_names_only_real_failures():
    api = FakeApi()
    api.health = {
        "healthy": False,
        "checked_at": "2026-09-25T21:00:00+00:00",
        "checks": [
            {"name": "freshness:AAPL.US", "ok": False, "detail": "stale"},
            {"name": "signup_email", "ok": False, "detail": "no smtp", "warning": True},
        ],
    }
    ex, _ = _executor(api)
    ctx, notifier = _ctx(ex, "health", FRIDAY)
    out = ex.execute(ctx)
    assert out.status == "failed" and out.detail["failed_checks"] == ["freshness:AAPL.US"]
    [n] = notifier.sent
    assert "signup_email" not in n.message


def test_wait_times_out():
    api = FakeApi(job_statuses=("running",))
    clock = iter(range(0, 10_000, 100))
    ex, _ = _executor(api, timeout_seconds=250, monotonic=lambda: next(clock))
    with pytest.raises(JobWaitTimeoutError):
        ex.execute(_ctx(ex, "tick", FRIDAY)[0])


def test_stop_abandons_the_wait():
    import threading

    api = FakeApi(job_statuses=("running",))
    ex, _ = _executor(api)
    stop = threading.Event()
    stop.set()
    ex.bind_stop(stop)
    with pytest.raises(JobWaitTimeoutError, match="keeps running"):
        ex.execute(_ctx(ex, "tick", FRIDAY)[0])


# ---- a slow update lets the lake go -----------------------------------------------------


def test_an_update_given_up_on_is_asked_to_stop():
    api = FakeApi(job_statuses=("running",))
    now = [0.0]
    ex, _ = _executor(api, monotonic=lambda: now[0])
    ex._sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)
    ctx, _ = _ctx(ex, "ingest_prices", FRIDAY)
    ctx = replace(ctx, spec=replace(ctx.spec, timeout=timedelta(minutes=1)))
    with pytest.raises(JobWaitTimeoutError):
        ex.execute(ctx)
    assert now[0] < 65
    assert ("POST", "/api/ingest/jobs/job_1/cancel", {}) in api.requests


@pytest.mark.parametrize("down", [True, False])
def test_an_outage_reaches_the_scheduler(down):
    api = FakeApi(
        job_statuses=("succeeded",),
        result={
            "run_id": 7,
            "status": "error",
            "tickers_ok": 0,
            "tickers_failed": 9,
            "outage": down,
        },
    )
    ex, _ = _executor(api)
    out = ex.execute(_ctx(ex, "ingest_prices", FRIDAY)[0])
    assert out.status == "failed"
    assert out.detail.get("outage", False) is down


@pytest.mark.parametrize("down", [True, False])
@pytest.mark.parametrize("backend", ["api", "in_process"])
def test_a_job_that_failed_for_every_ticker_still_says_why(down, backend):
    """REQ-DATA-ING-21: the job fails, and an outage is still asked again."""
    from stonks.scheduling.api_backend import ingest_job_outcome
    from stonks.scheduling.in_process import InProcessExecutor

    said = "The data provider could not supply 9 of 9 items."
    result = {"run_id": 7, "status": "error", "tickers_ok": 0, "tickers_failed": 9, "outage": down}
    if backend == "api":
        api = FakeApi(("failed",), error=said, result=result, error_detail="HTTPError: 422")
        ex, _ = _executor(api)
        out = ex.execute(_ctx(ex, "ingest_prices", FRIDAY)[0])
    else:
        job = SimpleNamespace(
            id="job_1", status="failed", parked=False, error=said, error_detail="x", result=result
        )
        runner = SimpleNamespace(wait=lambda job_id, timeout, until_paused: job)
        ex = InProcessExecutor(SimpleNamespace(runner=runner))
        out = ingest_job_outcome(*ex.run_job(job, "ingest", None))
    assert out.status == "failed" and out.detail["tickers_failed"] == 9
    assert out.detail.get("outage", False) is down
    assert down or out.detail["error"] == said


@pytest.mark.parametrize(("slow", "cancelled"), [(True, ["job_1"]), (False, [])])
def test_the_app_stops_a_slow_update_but_not_while_it_shuts_down(slow, cancelled):
    """``wait`` returns early while the app stops: that job goes on later."""
    import time

    from stonks.scheduling.in_process import InProcessExecutor

    asked: list[str] = []
    job = SimpleNamespace(id="job_1", status="running", parked=False)

    def wait(job_id: str, timeout: float, *, until_paused: bool) -> SimpleNamespace:
        if slow:
            time.sleep(timeout)
        return job

    runner = SimpleNamespace(wait=wait, cancel=asked.append)
    ex = InProcessExecutor(SimpleNamespace(runner=runner))
    with pytest.raises(JobWaitTimeoutError):
        ex.run_job(job, "ingest", None, cancel_after=0.05)
    assert asked == cancelled
    with pytest.raises(JobWaitTimeoutError):
        InProcessExecutor(SimpleNamespace(runner=runner), timeout_seconds=0.05).run_job(
            job, "lab", None
        )
    assert asked == cancelled  # only an update the trading lane waits for


# ---- an API that does not answer for a while -------------------------------------------


class AwayApi(FakeApi):
    """Answers a poll with each of ``answers`` in turn: a status code, "drop"
    for a lost connection or "ok". The last one repeats."""

    def __init__(self, *answers, path="/api/jobs/", **kw):
        super().__init__(**kw)
        self.answers = list(answers)
        self.away_path = path

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        if request.method == "GET" and self.away_path in request.url.path:
            answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
            if answer == "drop":
                raise httpx2.ReadTimeout("no answer")
            if answer != "ok":
                return httpx2.Response(answer, json={"title": "Service Unavailable"})
        return super().handler(request)

    @property
    def started(self) -> int:
        return sum(method == "POST" for method, _, _ in self.requests)


STORED = {"run_id": 7, "status": "ok", "tickers_ok": 1, "tickers_failed": 0}


def _timed(api: FakeApi) -> tuple[ApiExecutor, list[float]]:
    """An executor whose waits move a clock of its own."""
    now = [0.0]
    ex, _ = _executor(api, monotonic=lambda: now[0])
    ex._sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)
    return ex, now


@pytest.mark.parametrize("answer", [502, 503, 504, "drop"])
def test_a_poll_without_an_answer_does_not_end_the_run(answer):
    """A short restart of the app: its job goes on after it."""
    api = AwayApi("ok", *[answer] * 20, "ok", result=STORED)
    ex, _ = _timed(api)
    out = ex.execute(_ctx(ex, "ingest_prices", FRIDAY)[0])
    assert out.status == "succeeded" and out.detail["ingest_run_id"] == 7
    assert api.started == 1


def test_a_finished_job_whose_result_is_not_there_yet_is_asked_again():
    api = AwayApi(503, "drop", "ok", path="/result", job_statuses=("succeeded",), result=STORED)
    ex, _ = _timed(api)
    assert ex.execute(_ctx(ex, "ingest_prices", FRIDAY)[0]).status == "succeeded"


@pytest.mark.parametrize("answer", [401, 404, 500])
def test_an_answer_that_says_no_ends_the_run(answer):
    api = AwayApi(answer)
    ex, _ = _timed(api)
    with pytest.raises(SchedulerApiError):
        ex.execute(_ctx(ex, "ingest_prices", FRIDAY)[0])


def test_a_long_silence_ends_the_try_and_names_the_job():
    api = AwayApi("ok", "drop")
    ex, now = _timed(api)
    with pytest.raises(JobLeftRunning, match="not known") as err:
        ex.execute(_ctx(ex, "tick", FRIDAY)[0])
    assert err.value.job_id == "job_1"
    assert 5 * 60 <= now[0] <= 15 * 60


def _scheduled(tmp_path, ex: ApiExecutor, retries: int):
    from stonks.scheduling.runs import RunStore
    from stonks.scheduling.scheduler import Scheduler

    store = RunStore(tmp_path / "state.sqlite")
    store.migrate()
    spec = JobSpec("prices", "ingest_prices", SessionTrigger("XNYS"), retries=retries)
    at = datetime(2026, 9, 25, 21, tzinfo=UTC)
    notifier = Recorder()
    scheduler = Scheduler(
        [spec],
        store,
        settings=Settings(production={"universe": ["AAPL.US"]}),
        notifier=notifier,
        executor=ex,
        sleep=lambda seconds: False,
    )
    fire = Fire(at - timedelta(minutes=1), FRIDAY, FRIDAY.isoformat())
    return scheduler.run_one(spec, fire), store.get("prices", fire.key), notifier


def test_a_retry_waits_for_the_job_the_last_try_left_at_work(tmp_path):
    """The update runs once and spends the vendor's calls once."""
    api = AwayApi("ok", *["drop"] * 420, "ok", result=STORED)
    ex, _ = _timed(api)
    result, row, notifier = _scheduled(tmp_path, ex, retries=3)
    assert result.status == "succeeded" and row.detail["attempts"] == 2
    assert row.detail["job_id"] == "job_1"
    assert api.started == 1 and notifier.sent == []


def test_a_run_that_lost_sight_of_its_job_is_reported_with_the_job(tmp_path):
    ex, _ = _timed(AwayApi("ok", "drop"))
    result, row, notifier = _scheduled(tmp_path, ex, retries=0)
    assert result.status == "failed" and row.detail["job_id"] == "job_1"
    [sent] = notifier.sent
    assert "may still be running" in sent.message


def test_a_retry_starts_a_new_job_when_the_app_lost_the_old_one(tmp_path):
    api = AwayApi("ok", *["drop"] * 420, 404, "ok", result=STORED)
    ex, _ = _timed(api)
    result, _, _ = _scheduled(tmp_path, ex, retries=3)
    assert result.status == "succeeded" and api.started == 2


@pytest.mark.parametrize(("status", "posts"), [("running", 0), ("interrupted", 1)])
def test_a_run_cut_off_with_the_scheduler_finds_its_job_or_starts_a_new_one(
    tmp_path, status, posts
):
    """The app may have gone on alone, or have gone down too."""
    from stonks.scheduling.runs import RunStore
    from stonks.scheduling.scheduler import Scheduler

    store = RunStore(tmp_path / "state.sqlite")
    store.migrate()
    spec = JobSpec("tick", "tick", SessionTrigger("XNYS"), repeat_interrupted=True)
    fire = spec.trigger.next_fire(datetime(2026, 9, 25, tzinfo=UTC))
    assert fire is not None
    at = fire.scheduled_for
    run_id = store.claim(spec, fire, instance_id="gone", now=at, catch_up=False)
    first, _ = _executor(FakeApi(job_statuses=("running",)))
    first._sleep = lambda seconds: (_ for _ in ()).throw(KeyboardInterrupt)
    ctx, _ = _ctx(first, "tick", FRIDAY)
    with pytest.raises(KeyboardInterrupt):
        first.execute(replace(ctx, fire=fire, keep=lambda resume: store.keep(run_id, resume)))

    api = FakeApi(job_statuses=(status, "succeeded"))
    ex, _ = _executor(api)
    now = at + timedelta(minutes=5)
    scheduler = Scheduler(
        [spec],
        store,
        settings=Settings(production={"universe": ["AAPL.US"]}),
        notifier=Recorder(),
        executor=ex,
        clock=SimpleNamespace(now=lambda: now),
    )
    scheduler.start()
    scheduler.run_pending()
    assert store.get("tick", fire.key).id == run_id
    assert sum(m == "POST" for m, _, _ in api.requests) == posts
