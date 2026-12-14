"""A full disk, a held lake or state lock, and a vendor that refuses: the
job at work fails with a plain sentence, both stores stay readable, and no
row stays ``running`` (REQ-OPS-XC-13, REQ-QUAL-RES-10, REQ-QUAL-TEST-10)."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest

from stonks.app.errors import ConfigurationError
from stonks.app.ingest import IngestRequest
from stonks.app.jobs import JobRunner, JobStore
from stonks.ingest.pipeline import IngestPipeline
from stonks.scheduling.config import SchedulerConfig
from stonks.scheduling.jobs import JobSpec
from stonks.scheduling.runs import RunStore
from stonks.scheduling.scheduler import Scheduler
from stonks.scheduling.triggers import IntervalTrigger
from stonks.store.failures import DISK_FULL, LAKE_LOCKED, STATE_LOCKED
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.fixtures.db_templates import copy_migrated_lake
from tests.integration.app.conftest import make_fake_source

WAIT = 60.0
PRICES = IngestRequest(kind="prices", tickers=["NEW.US"])


def _running(settings) -> dict[str, int]:
    """Rows still marked running, and proof that both stores can be read."""
    with DuckDBLake(settings.lake.path) as lake:
        assert lake.sql("SELECT COUNT(*) AS n FROM bars").n[0] > 0
        ingest = int(
            lake.sql("SELECT COUNT(*) AS n FROM ingest_runs WHERE status = 'running'").n[0]
        )
    with SqliteState(settings.state.path) as state:
        jobs = state.sql("SELECT COUNT(*) FROM jobs WHERE status IN ('queued', 'running')")
        runs = state.sql("SELECT COUNT(*) FROM scheduled_runs WHERE status = 'running'")
    return {"ingest_runs": ingest, "jobs": jobs[0][0], "scheduled_runs": runs[0][0]}


NONE_RUNNING = {"ingest_runs": 0, "jobs": 0, "scheduled_runs": 0}


def _eventually(check, timeout: float = WAIT) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.02)


# ---- a full disk -----------------------------------------------------------------


def test_a_full_lake_disk_fails_the_job_with_a_plain_sentence(services, settings, faults):
    with faults.full_disk(state=False):
        job = services.jobs.wait(services.ingest.submit(PRICES).id, timeout=WAIT)
    assert job.status == "failed"
    assert job.error == DISK_FULL
    assert "not enough space" in (job.error_detail or "").lower()
    assert _running(settings) == NONE_RUNNING


def test_a_disk_that_fills_during_the_update_leaves_no_running_row(
    services, settings, faults, monkeypatch
):
    """The row was opened, then the disk filled, so the run could not close
    it either. The next update closes it."""
    opened = IngestPipeline._run_units

    def fills_up(self, *, on_open=None, **kwargs):
        from tests.faults.harness import _LakeConnection, _refuse_lake_write

        def full(run_id: int) -> None:
            if on_open is not None:
                on_open(run_id)
            self._lake._con = _LakeConnection(self._lake._con, _refuse_lake_write)

        return opened(self, on_open=full, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(IngestPipeline, "_run_units", fills_up)
        job = services.jobs.wait(services.ingest.submit(PRICES).id, timeout=WAIT)
    assert job.status == "failed" and job.error == DISK_FULL
    again = services.jobs.wait(services.ingest.submit(PRICES).id, timeout=WAIT)
    assert again.status == "succeeded", again.error
    assert _running(settings) == NONE_RUNNING


def test_an_update_ends_at_the_first_write_a_full_disk_refuses(tmp_path, faults):
    """Every later ticker would fail the same way."""
    copy_migrated_lake(tmp_path / "lake.duckdb")
    source = make_fake_source()
    asked: list[str] = []
    fetch = source.fetch_prices

    def counted(ticker, since=None, until=None):
        asked.append(ticker)
        return fetch("NEW.US", since, until)

    source.fetch_prices = counted
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:

        def full(*_args, **_kwargs):
            raise OSError(28, "No space left on device")

        lake.upsert_bars = lake.upsert_prices = full  # type: ignore[method-assign]
        with pytest.raises(OSError, match="No space left"):
            IngestPipeline(source, lake).run_prices(["NEW.US", "B.US", "C.US"])
        assert asked == ["NEW.US"]
        [row] = lake.sql("SELECT status, error FROM ingest_runs").to_dict("records")
        assert row == {"status": "error", "error": DISK_FULL}


@pytest.mark.parametrize("fault", ["full_disk", "state_held"])
def test_a_job_whose_last_write_fails_is_closed_when_the_store_is_back(tmp_path, faults, fault):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    runner = JobRunner(JobStore(path), retry_delays=(0.0,))
    runner.finish_retry_seconds = 0.05
    broken = faults.full_disk() if fault == "full_disk" else faults.state_held(path)
    inside = []

    def work(_params, _ctx):
        broken.__enter__()
        inside.append(True)
        raise RuntimeError("the work failed too")

    runner.register("probe", work)
    try:
        job = runner.submit("probe", {})
        _eventually(lambda: inside and not runner.is_tracked(job.id))
        assert runner.store.get(job.id).status == "running"  # nothing could be written
    finally:
        broken.__exit__(None, None, None)
    _eventually(lambda: runner.store.get(job.id).status == "failed")
    runner.shutdown()


# ---- the scheduler ---------------------------------------------------------------


class _Failing:
    """An executor whose action meets ``error``, and breaks the disk first
    when given a context."""

    def __init__(self, error: Exception, broken=None) -> None:
        self._error = error
        self._broken = broken

    def execute(self, _ctx):
        if self._broken is not None:
            self._broken.__enter__()
        raise self._error

    def bind_stop(self, _stop) -> None: ...

    def recover(self, _settings) -> None: ...

    def close(self) -> None: ...


class _Quiet:
    def notify(self, _notification) -> None: ...


def _scheduler(path, executor) -> tuple[Scheduler, RunStore, JobSpec]:
    store = RunStore(path)
    store.migrate()
    spec = JobSpec(name="prices", action="probe", trigger=IntervalTrigger(timedelta(minutes=5)))
    scheduler = Scheduler(
        [spec],
        store,
        settings=None,
        notifier=_Quiet(),  # type: ignore[arg-type]
        config=SchedulerConfig(),
        executor=executor,
    )
    scheduler.finish_retry_seconds = 0.05
    return scheduler, store, spec


def _fire(spec):
    now = datetime.now(UTC)
    return spec.trigger.fires_between(now - timedelta(minutes=10), now)[-1]


def test_a_scheduled_run_on_a_full_disk_reads_plainly(tmp_path):
    error = OSError(28, "No space left on device")
    scheduler, store, spec = _scheduler(tmp_path / "state.sqlite", _Failing(error))
    fire = _fire(spec)
    assert scheduler.run_one(spec, fire).status == "failed"
    run = store.get("prices", fire.key)
    assert run is not None and run.status == "failed" and run.error == DISK_FULL


def test_a_scheduled_run_whose_row_cannot_be_closed_is_closed_later(tmp_path, faults):
    path = tmp_path / "state.sqlite"
    broken = faults.full_disk(lake=False)
    scheduler, store, spec = _scheduler(path, _Failing(RuntimeError("boom"), broken))
    fire = _fire(spec)
    try:
        assert scheduler.run_one(spec, fire).status == "failed"
        assert store.get("prices", fire.key).status == "running"
    finally:
        broken.__exit__(None, None, None)
    _eventually(lambda: store.get("prices", fire.key).status == "failed")


# ---- locks -----------------------------------------------------------------------


def test_a_lake_another_process_holds_fails_the_job_plainly(settings, seeded, faults):
    from stonks.app.context import AppContext

    runner = JobRunner(JobStore(settings.state.path))
    context = AppContext(settings)  # not started: this process holds no lake

    def reads_the_lake(_params, _ctx):
        with context.lake() as lake:
            return int(lake.sql("SELECT COUNT(*) AS n FROM bars").n[0])

    runner.register("probe", reads_the_lake)
    with faults.lake_held(settings.lake.path):
        job = runner.wait(runner.submit("probe", {}).id, timeout=WAIT)
    assert job.status == "failed" and job.error == LAKE_LOCKED
    after = runner.wait(runner.submit("probe", {}).id, timeout=WAIT)
    assert after.status == "succeeded", after.error
    runner.shutdown()
    assert _running(settings) == NONE_RUNNING


def test_a_state_db_locked_for_long_fails_the_job_plainly(settings, seeded, faults):
    runner = JobRunner(JobStore(settings.state.path))

    def writes_state(_params, _ctx):
        with faults.state_held(settings.state.path), SqliteState(settings.state.path) as state:
            state.execute("DELETE FROM fills WHERE id = -1")

    runner.register("probe", writes_state)
    job = runner.wait(runner.submit("probe", {}).id, timeout=WAIT)
    assert job.status == "failed" and job.error == STATE_LOCKED
    runner.shutdown()


# ---- the vendor ------------------------------------------------------------------


def test_a_missing_vendor_key_fails_the_job_plainly(settings, seeded):
    from stonks.app.context import AppContext
    from stonks.app.services import Services

    services = Services.create(AppContext(settings))
    services.start()
    try:
        # asking for an update says so at once, before there is a job
        with pytest.raises(ConfigurationError, match="EODHD_API_KEY"):
            services.ingest.submit(PRICES)
        # a job queued while the key was still there fails with the reason
        queued = services.runner.submit("ingest", PRICES.model_dump(mode="json"))
        job = services.jobs.wait(queued.id, timeout=WAIT)
    finally:
        services.shutdown()
    assert job.status == "failed"
    assert "EODHD_API_KEY" in (job.error or "") and "Error:" not in (job.error or "")
    assert _running(settings) == NONE_RUNNING


@pytest.mark.parametrize("status", [401, 402])
def test_a_vendor_refusal_fails_the_update_and_closes_its_row(settings, seeded, faults, status):
    source, calls = faults.vendor(status)
    with DuckDBLake(settings.lake.path) as lake:
        result = IngestPipeline(source, lake).run_prices(["UP.US"])
        assert result.status == "error" and result.tickers_failed == 1
        [row] = lake.sql("SELECT status, error FROM ingest_runs ORDER BY id DESC LIMIT 1").to_dict(
            "records"
        )
    assert calls, "the vendor was asked"
    assert row["status"] == "error" and row["error"]
    assert "not-a-real-key" not in row["error"]
    assert _running(settings) == NONE_RUNNING
