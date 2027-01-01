"""Scheduler backends against the real app: the ``api`` backend through the
FastAPI app (TestClient behind an httpx2 MockTransport) and the
``in_process`` backend on the app's own services and JobRunner."""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import UTC, date, datetime

import httpx2
import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.app.reruns import RerunService, TrialRerunsView
from stonks.core.clock import FixedClock
from stonks.ingest.metadata_bundle import MetadataBundle
from stonks.ingest.schemas import StockSplitRow
from stonks.notify import Notification, Notifier
from stonks.production.trial_rerun import latest_rerun
from stonks.registry.store import StrategyRegistry
from stonks.scheduling.api_backend import ApiExecutor
from stonks.scheduling.api_client import SchedulerApiClient, SchedulerApiError
from stonks.scheduling.config import SchedulerConfig
from stonks.scheduling.in_process import InProcessExecutor, start_in_process_scheduler
from stonks.scheduling.jobs import JobSpec, RunContext
from stonks.scheduling.runs import RunStore
from stonks.scheduling.scheduler import InstanceLock, Scheduler
from stonks.scheduling.triggers import Fire, SessionTrigger
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.integration.app.conftest import API_TOKEN
from tests.integration.app.live_books import live_book

BASE = "http://127.0.0.1:8000"
_HOP = {"content-length", "content-encoding", "transfer-encoding"}


class Recorder(Notifier):
    def __init__(self) -> None:
        self.sent: list[Notification] = []

    def _send(self, n: Notification) -> None:
        self.sent.append(n)


def bridge(tc: TestClient) -> httpx2.MockTransport:
    def handler(request: httpx2.Request) -> httpx2.Response:
        headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP}
        resp = tc.request(
            request.method, request.url.raw_path.decode(), headers=headers, content=request.content
        )
        out = [(k, v) for k, v in resp.headers.items() if k.lower() not in _HOP | {"host"}]
        return httpx2.Response(resp.status_code, headers=out, content=resp.content)

    return httpx2.MockTransport(handler)


@pytest.fixture
def api_executor(settings, seeded, fake_source):
    app = create_app(settings, source_factory=lambda: fake_source, sse_poll_seconds=0.02)
    with TestClient(app, client=("127.0.0.1", 50000)) as tc:
        client = SchedulerApiClient(BASE, token=API_TOKEN, transport=bridge(tc))
        ex = ApiExecutor(client, poll_seconds=0.02)
        yield ex
        ex.close()


def _ctx(settings, ex, action: str, as_of: date, **params) -> tuple[RunContext, Recorder]:
    notifier = Recorder()
    at = datetime(as_of.year, as_of.month, as_of.day, 21, tzinfo=UTC)
    return (
        RunContext(
            spec=JobSpec(action, action, SessionTrigger("XNYS"), params=params),
            fire=Fire(at, as_of, as_of.isoformat()),
            run_id="srun_it",
            now=at,
            settings=settings,
            notifier=notifier,
            executor=ex,
        ),
        notifier,
    )


def _ticks(settings) -> list:
    with SqliteState(settings.state.path) as s:
        return [r["id"] for r in s.sql("SELECT id FROM tick_runs ORDER BY started_at")]


# ---- api backend -------------------------------------------------------------------------


def test_api_tick_runs_through_the_api(settings, api_executor):
    ctx, _ = _ctx(settings, api_executor, "tick", date(2026, 3, 23), tickers=["UP.US"])
    out = api_executor.execute(ctx)
    assert out.status == "succeeded", out.detail
    assert out.detail["tick_id"].startswith("tick_2026-03-23_")
    assert out.detail["tick_id"] in _ticks(settings)


def test_api_backdated_tick_is_skipped(settings, api_executor):
    ctx, _ = _ctx(settings, api_executor, "tick", date(2026, 3, 19), tickers=["UP.US"])
    out = api_executor.execute(ctx)
    assert out.status == "skipped" and out.detail["reason"] == "backdated"


def test_api_ingest_runs_through_the_api(settings, api_executor):
    ctx, _ = _ctx(settings, api_executor, "ingest_prices", date(2026, 4, 2), tickers=["NEW.US"])
    out = api_executor.execute(ctx)
    assert out.status == "succeeded", out.detail
    assert out.detail["tickers_ok"] == 1


def test_api_health_reads_the_report(settings, api_executor):
    ctx, notifier = _ctx(settings, api_executor, "health", date(2026, 9, 25), tickers=["UP.US"])
    out = api_executor.execute(ctx)
    # seeded bars end 2026-04-01: stale by September
    assert out.status == "failed" and "freshness:UP.US" in out.detail["failed_checks"]
    assert len(notifier.sent) == 1
    # the scheduled job (not a report read) opens the operational halt
    with SqliteState(settings.state.path) as s:
        kinds = [r["kind"] for r in s.sql("SELECT kind FROM risk_halts WHERE cleared_at IS NULL")]
    assert kinds == ["operational"]


def test_scheduler_loop_on_the_api_backend(settings, api_executor, tmp_path):
    store = RunStore(settings.state.path)
    store.migrate()
    spec = JobSpec("tick", "tick", SessionTrigger("XNYS"), params={"tickers": ["UP.US"]})
    sched = Scheduler([spec], store, settings=settings, notifier=Recorder(), executor=api_executor)
    fire = spec.trigger.next_fire(datetime(2026, 3, 23, tzinfo=UTC))
    result = sched.run_one(spec, fire)
    assert result.status == "succeeded"
    assert store.get("tick", "2026-03-23").detail["tick_id"].startswith("tick_2026-03-23_")


def _on_trial_since(settings, day: date) -> None:
    """One more strategy, on trial since ``day``."""
    since = FixedClock(datetime(day.year, day.month, day.day, 9, tzinfo=UTC))
    with SqliteState(settings.state.path) as state:
        StrategyRegistry(
            state=state, artifacts_dir=settings.registry.artifacts_dir, clock=since.now
        ).register(
            BuyAndHold({"ticker": "UP.US", "allocation": 1.0}), reports=[], strategy_id="on_trial"
        )


def _check_trial_rerun(settings, ex) -> None:
    """REQ-LEAD-GAP-9: the weekly job runs the version on trial from the day
    it went on trial, through the lab's own backtest."""
    settings.production.universe = ["UP.US"]
    _on_trial_since(settings, date(2026, 3, 2))
    ctx, _ = _ctx(settings, ex, "trial_reruns", date(2026, 3, 21))
    out = ex.execute(ctx)
    assert out.status == "succeeded", out.detail
    # bah_shadow went on trial only now, its first session is still ahead
    assert out.detail == {"ran": 1, "failed": [], "moved": {}}
    with SqliteState(settings.state.path) as state:
        found = latest_rerun(state, "on_trial")
        looks = state.sql("SELECT COUNT(*) AS n FROM lab_trials")[0]["n"]
    assert found is not None and found.missing is None
    assert (found.on_trial_since, found.through) == (date(2026, 3, 2), date(2026, 3, 20))
    assert found.points[-1][1] > 1.0  # UP.US only rises
    assert looks == 0


def test_api_reruns_the_strategies_on_trial(settings, api_executor):
    _check_trial_rerun(settings, api_executor)


def test_a_long_rerun_is_waited_for_and_never_started_twice(settings, api_executor, monkeypatch):
    """The server stops waiting for its own route after the request budget
    and answers 503, while the rerun goes on. The job waits for its answer."""
    started: list[date | None] = []

    def slow(self, as_of=None):
        started.append(as_of)
        time.sleep(0.6)
        return TrialRerunsView(ran=3, failed=[], moved={"mom": 1})

    monkeypatch.setattr(RerunService, "trial_reruns", slow)
    monkeypatch.setattr(settings.api, "request_budget_seconds", 0.2)
    ctx, _ = _ctx(settings, api_executor, "trial_reruns", date(2026, 3, 21))
    out = api_executor.execute(ctx)
    assert (out.status, out.detail) == ("succeeded", {"ran": 3, "failed": [], "moved": {"mom": 1}})
    assert started == [date(2026, 3, 21)]


def test_a_rerun_the_server_refuses_fails_at_once(settings, api_executor):
    api_executor.client.close()
    client = SchedulerApiClient(
        BASE,
        token=API_TOKEN,
        transport=httpx2.MockTransport(lambda _: httpx2.Response(403, json={"code": "forbidden"})),
    )
    ctx, _ = _ctx(settings, ApiExecutor(client), "trial_reruns", date(2026, 3, 21))
    with pytest.raises(SchedulerApiError, match="403"):
        ctx.executor.execute(ctx)


def test_the_update_of_public_records_runs_through_the_server(settings, api_executor):
    ctx, _ = _ctx(settings, api_executor, "record_updates", date(2026, 3, 21))
    out = api_executor.execute(ctx)
    assert (out.status, out.detail) == ("skipped", {"reason": "no record is public"})


def test_an_update_that_failed_is_a_failed_run():
    from stonks.scheduling.local import record_updates_outcome

    view = {"updated": 1, "failed": 1, "taken_down": 0, "waiting": 0, "reason": None}
    assert record_updates_outcome(view).status == "failed"
    assert record_updates_outcome({**view, "failed": 0}).status == "succeeded"
    off = record_updates_outcome({**view, "updated": 0, "failed": 0, "reason": "off"})
    assert off.status == "skipped" and off.detail["reason"] == "off"


# ---- in_process backend ------------------------------------------------------------------


def test_in_process_tick_and_ingest(settings, services):
    ex = InProcessExecutor(services)
    ctx, _ = _ctx(settings, ex, "tick", date(2026, 3, 23), tickers=["UP.US"])
    out = ex.execute(ctx)
    assert out.status == "succeeded", out.detail
    ctx, _ = _ctx(settings, ex, "ingest_prices", date(2026, 4, 2), tickers=["NEW.US"])
    assert ex.execute(ctx).status == "succeeded"
    # asset classes come from the lake here: UP.US is an equity, closed on Thanksgiving
    ctx, _ = _ctx(settings, ex, "tick", date(2026, 11, 26), tickers=["UP.US"])
    assert ex.execute(ctx).detail["reason"] == "market_closed"


@pytest.mark.parametrize("backend", ["api", "in_process"])
def test_the_metadata_job_stores_the_splits_the_next_tick_applies(
    settings, seeded, fake_source, monkeypatch, request, backend
):
    seen: list[set[str]] = []

    def fetch(ticker, parts):
        seen.append(set(parts))
        split = StockSplitRow(ticker=ticker, date=date(2026, 4, 1), ratio=2.0)
        return MetadataBundle(splits=(split,))

    monkeypatch.setattr(fake_source, "fetch_metadata_parts", fetch, raising=False)
    if backend == "api":
        ex = request.getfixturevalue("api_executor")
    else:
        ex = InProcessExecutor(request.getfixturevalue("services"))
    ctx, _ = _ctx(settings, ex, "ingest_metadata", date(2026, 4, 1), tickers=["UP.US"])
    out = ex.execute(ctx)
    assert out.status == "succeeded", out.detail
    assert seen == [{"profile", "dividends", "splits"}]
    with DuckDBLake(settings.lake.path) as lake:
        assert len(lake.sql("SELECT * FROM stock_splits WHERE ticker = 'UP.US'")) == 1


@pytest.mark.parametrize("backend", ["api", "in_process"])
def test_the_metadata_job_fails_while_the_splits_of_a_held_ticker_are_unread(
    settings, seeded, fake_source, monkeypatch, request, backend
):
    """The other ticker worked, so the ingest itself is only partial."""
    asked: list[str] = []

    def fetch(ticker, parts):
        asked.append(ticker)
        return MetadataBundle(failed_parts=("splits",) if ticker == "UP.US" else ())

    monkeypatch.setattr(fake_source, "fetch_metadata_parts", fetch, raising=False)
    if backend == "api":
        ex = request.getfixturevalue("api_executor")
    else:
        ex = InProcessExecutor(request.getfixturevalue("services"))
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " created_at, updated_at) VALUES ('w', 'UP.US', 'buy', 1, 'market', 'pending',"
            " 'x', 'x')"
        )
    day = date(2026, 4, 1)
    ctx, _ = _ctx(settings, ex, "ingest_metadata", day, tickers=["UP.US", "FLAT.US"])
    out = ex.execute(ctx)
    assert (out.status, out.alerted) == ("failed", False)
    assert out.detail["ingest_status"] == "partial"
    assert "UP.US" not in str(out.detail)  # what somebody holds is private
    assert out.retry_tickers == ("UP.US",)

    asked.clear()
    assert ex.execute(replace(ctx, retry_tickers=out.retry_tickers)).status == "failed"
    assert asked == ["UP.US"]


@pytest.mark.parametrize(("as_of", "buys"), [(date(2026, 4, 2), 0), (date(2026, 4, 1), 1)])
def test_a_scheduled_tick_after_a_failed_ingest_places_no_buys(settings, services, as_of, buys):
    """TO-10: the seeded bars end 2026-04-01. On 04-02 the session's bar is
    missing (the price ingest failed), so the scheduled tick buys nothing,
    though the 7-day staleness window alone would let it."""
    from stonks.core.protocols import SurvivalReport
    from stonks.registry.store import StrategyRegistry
    from stonks.strategies.examples.buy_and_hold import BuyAndHold
    from tests.fixtures.governance import seed_status

    with SqliteState(settings.state.path) as s:
        registry = StrategyRegistry(state=s, artifacts_dir=settings.registry.artifacts_dir)
        sid = registry.register(
            BuyAndHold({"ticker": "FLAT.US", "allocation": 0.2}),
            reports=[SurvivalReport(test_id="oos", passed=True, metrics={})],
            strategy_id="bah_flat",
        )
        seed_status(registry, "bah_active", "retired")
        seed_status(registry, sid, "active", default_book=True)
    ex = InProcessExecutor(services)
    ctx, _ = _ctx(settings, ex, "tick", as_of, tickers=["FLAT.US"])
    out = ex.execute(ctx)
    assert out.status == "succeeded", out.detail
    assert out.detail["orders_placed"] == buys


def test_in_process_health(settings, services):
    ex = InProcessExecutor(services)
    ctx, notifier = _ctx(settings, ex, "health", date(2026, 9, 25), tickers=["UP.US"])
    assert ex.execute(ctx).status == "failed"
    assert len(notifier.sent) == 1


def test_start_and_stop_inside_the_api_process(settings, services, tmp_path):
    config = SchedulerConfig(lock_path=tmp_path / "s.lock", poll_seconds=3600)
    handle = start_in_process_scheduler(services, settings, config=config, notifier=Recorder())
    assert handle is not None and handle.thread.is_alive()
    # a second scheduler (e.g. a separate worker) can't start meanwhile
    assert start_in_process_scheduler(services, settings, config=config) is None
    handle.stop(timeout=10)
    assert not handle.thread.is_alive()
    InstanceLock(tmp_path / "s.lock").acquire()  # released


def test_disabled_in_process_scheduler_does_not_start(settings, services):
    assert (
        start_in_process_scheduler(services, settings, config=SchedulerConfig(enabled=False))
        is None
    )


def test_the_hosted_scheduler_runs_jobs_with_the_current_overrides(settings, services, tmp_path):
    """A console override written after the server started reaches the
    next scheduled job (``next_run``), not only after a restart."""
    from stonks.config_overrides import OverrideStore

    config = SchedulerConfig(lock_path=tmp_path / "s.lock", poll_seconds=3600, jobs=[])
    handle = start_in_process_scheduler(services, settings, config=config, notifier=Recorder())
    assert handle is not None
    try:
        with SqliteState(settings.state.path) as state:
            OverrideStore(state).set(
                "production.universe", ["NEW.US"], actor="user:ada", reason="new universe"
            )
        services.context.invalidate_settings()
        current = handle.scheduler._current_settings(None)
        assert current.production.universe == ["NEW.US"]
    finally:
        handle.stop(timeout=10)


def test_the_in_process_backend_reads_a_crashed_jobs_raw_error(services):
    """A crash stores a plain sentence for people; the scheduler classifies
    the outcome (a PreTickError never alerted) from the raw error."""

    def boom(params, ctx):
        raise RuntimeError("kaput")

    services.runner.register("sched_boom", boom)
    job = services.runner.submit("sched_boom", {})
    status, error, result, _ = InProcessExecutor(services).run_job(job, "sched_boom", None)
    assert (status, error, result) == ("failed", "RuntimeError: kaput", None)


def test_in_process_reruns_the_strategies_on_trial(settings, services):
    _check_trial_rerun(settings, InProcessExecutor(services))


@pytest.mark.parametrize("backend", ["api", "in_process"])
def test_the_gate_day_job_stores_the_real_money_record_while_the_server_holds_the_lake(
    settings, request, backend
):
    if backend == "api":
        ex = request.getfixturevalue("api_executor")
    else:
        ex = InProcessExecutor(request.getfixturevalue("services"))
    pid = live_book(settings, "usr_owner", stages=("broker_paper", "live_small"))
    ctx, _ = _ctx(settings, ex, "live_gate_days", date(2026, 4, 1))
    with DuckDBLake(settings.lake.path):  # the server's own open connection
        out = ex.execute(ctx)
    assert out.status == "succeeded", out.detail
    assert out.detail["real_money_records"] == 1
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT portfolio_id, session_date FROM live_record_days")
    assert [tuple(r) for r in rows] == [(pid, "2026-04-01")]
