"""Prepare for restart (docs/design/auto-deploy.md section 12): a deploy
while work runs loses nothing. Each scenario drains the app, stops it the
way ``stonks serve`` does after a drained exit, starts a fresh app on the
same files and checks the work carried on. A fake vendor, no network."""

from __future__ import annotations

import asyncio
import threading
from datetime import date

import pytest

from stonks.app.context import AppContext
from stonks.app.drain import DrainRefused, wait_until
from stonks.app.errors import ConflictError, ValidationError
from stonks.app.ingest import IngestRequest
from stonks.app.services import Services
from stonks.autodeploy.contract import DrainRequest
from stonks.ingest.schemas import RawPriceBar
from stonks.ops.backup import _working_in, configured_target
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.app.conftest import FakeDataSource

WAIT = 30.0

pytestmark = pytest.mark.usefixtures("no_trading_due")


def _request(**extra) -> DrainRequest:
    return DrainRequest(origin="deploy", reason="test", deadline_s=600, expiry_s=600, **extra)


def _fresh(settings, source) -> Services:
    svc = Services.create(AppContext(settings, source_factory=lambda: source))
    svc.start()
    return svc


def _drained(svc: Services) -> bool:
    status = svc.drain.status()
    return status is not None and status.state == "drained"


def _exit_and_restart(svc: Services, settings, source) -> Services:
    """What a deploy does once the app is drained: exit (code 75), stop
    through the normal shutdown, start the new release, resume."""
    exits: list[bool] = []
    svc.drain.exit_hook = lambda: exits.append(True)
    assert svc.drain.exit().state == "exiting"
    assert exits == [True]
    svc.shutdown(wait=True)
    fresh = _fresh(settings, source)
    fresh.drain.resume_after_start(background=False)
    return fresh


def _crash_records(settings) -> int:
    """What a crash leaves (REQ-OPS-CD-60): an interrupted or not-run job,
    a scheduled run still ``running``, a backfill unit's crash count."""
    with SqliteState(settings.state.path) as state:
        jobs = state.sql(
            "SELECT COUNT(*) AS n FROM jobs WHERE error LIKE 'interrupted%'"
            " OR error LIKE 'not run%'"
        )
        runs = state.sql("SELECT COUNT(*) AS n FROM scheduled_runs WHERE status = 'running'")
        units = state.sql("SELECT COUNT(*) AS n FROM backfill_units WHERE crashes > 0")
    return int(jobs[0]["n"]) + int(runs[0]["n"]) + int(units[0]["n"])


class BlockingSource(FakeDataSource):
    """Holds the fetch of ``hold`` until ``release`` is set."""

    def __init__(self, tickers: list[str], hold: str) -> None:
        bar = {"open": 10.0, "high": 11.0, "low": 9.0, "close": 10.5}
        bar |= {"adj_close": 10.5, "volume": 100}
        super().__init__(
            prices={
                t: [RawPriceBar(ticker=t, date=date(2026, 4, 1), **bar)]  # type: ignore[arg-type]
                for t in tickers
            }
        )
        self.hold = hold
        self.fetched: list[str] = []
        self.waiting = threading.Event()
        self.release = threading.Event()

    def fetch_prices(self, ticker, since=None, until=None):  # type: ignore[override]
        if ticker == self.hold and not self.release.is_set():
            self.waiting.set()
            assert self.release.wait(WAIT), "the test never released the source"
        self.fetched.append(ticker)
        return super().fetch_prices(ticker, since, until)


# ---- queued jobs ----------------------------------------------------------------------


def test_jobs_queued_during_a_drain_are_held_and_run_after_the_restart(settings, seeded):
    source = FakeDataSource()
    svc = _fresh(settings, source)
    svc.drain.start(_request(), actor="test")
    assert wait_until(lambda: _drained(svc), WAIT)
    job = svc.backups.submit()  # a normal job while drained: held
    assert svc.runner.store.get(job.id).status == "queued"
    assert svc.runner.store.get(job.id).held
    status = svc.drain.status()
    assert status is not None
    assert any(i.job_id == job.id and i.state == "held" for i in status.items)
    fresh = _exit_and_restart(svc, settings, source)
    try:
        assert wait_until(
            lambda: fresh.runner.store.get(job.id).status in ("succeeded", "failed"), WAIT
        )
        assert fresh.runner.store.get(job.id).status == "succeeded"
        report = fresh.drain.resume_report()
        assert report is not None and report.complete
        assert [(i.job_id, i.paused_as, i.outcome) for i in report.items] == [
            (job.id, "held", "resumed")
        ]
        assert fresh.drain.status().state == "exited"  # type: ignore[union-attr]
    finally:
        fresh.shutdown()
    assert _crash_records(settings) == 0


def test_the_deploy_backup_still_runs_while_drained(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    try:
        svc.drain.start(_request(), actor="test")
        assert wait_until(lambda: _drained(svc), WAIT)
        job = svc.backups.submit(during_drain=True)
        assert wait_until(lambda: svc.runner.store.get(job.id).status == "succeeded", WAIT)
        assert _drained(svc)
    finally:
        svc.shutdown()


def test_the_backup_is_prepared_beside_a_lake_writer_and_once_at_a_time(settings, seeded):
    """REQ-OPS-CD-18: the links for the next backup are made while an ingest
    holds the lake lane; a second ask joins the one under way."""
    with DuckDBLake(settings.lake.path) as lake:
        lake.migrate_bars_to_parquet()
    svc = _fresh(settings, FakeDataSource())
    hold, busy = threading.Event(), threading.Event()

    def writer(params, ctx):
        busy.set()
        assert hold.wait(WAIT)

    svc.runner.register("test_writer", writer, lock="lake_write", restart="wait")
    root = configured_target(settings).root
    try:
        svc.runner.submit("test_writer", {})
        assert busy.wait(WAIT)
        with _working_in(root, lambda: None):  # the first one waits here
            first = svc.backups.submit_prepare()
            assert svc.backups.submit_prepare().id == first.id
            # It is nothing an update has to wait for.
            kinds = {b.label.split()[0] for b in svc.drain.readiness().blockers}
            assert "backup" not in kinds
        done = svc.runner.wait(first.id, timeout=WAIT)
        assert done.status == "succeeded" and done.result["files"] > 0
        assert svc.backups.list() == []
        assert (root / "bars.spare").is_dir()
        hold.set()
        svc.drain.start(_request(), actor="test")
        assert wait_until(lambda: _drained(svc), WAIT)
        job = svc.runner.wait(svc.backups.submit(during_drain=True).id, timeout=WAIT)
        assert job.status == "succeeded"
        assert svc.backups.verify(job.result["backup_id"]).ok
        assert not (root / "bars.spare").exists()  # the backup took them
    finally:
        hold.set()
        svc.shutdown()


# ---- an ingest parks between batches ----------------------------------------------------


def test_an_ingest_parks_between_batches_and_resumes_with_the_rest(settings, seeded):
    tickers = ["AAA.US", "BBB.US", "CCC.US"]
    source = BlockingSource(tickers, hold="AAA.US")
    svc = _fresh(settings, source)
    try:
        job = svc.ingest.submit(IngestRequest(kind="prices", source="eodhd", tickers=tickers))
        assert source.waiting.wait(WAIT)
        svc.drain.start(_request(), actor="test")
        status = svc.drain.status()
        assert status is not None and status.state == "draining"
        assert any(i.job_id == job.id and i.state == "busy" for i in status.items)
        source.release.set()  # the batch in flight finishes, then it parks
        assert wait_until(lambda: _drained(svc), WAIT)
        parked = svc.runner.store.get(job.id)
        assert parked.status == "queued" and parked.parked
        assert svc.runner.store.resume_of(job.id)["tickers_left"] == ["BBB.US", "CCC.US"]
    finally:
        source.release.set()
    fresh = _exit_and_restart(svc, settings, source)
    try:
        assert wait_until(lambda: fresh.runner.store.get(job.id).status == "succeeded", WAIT)
        result = fresh.runner.store.get(job.id).result
        assert result["tickers_ok"] == 3
        assert sorted(source.fetched) == sorted(tickers)  # nothing fetched twice
        report = fresh.drain.resume_report()
        assert report is not None
        assert [(i.paused_as, i.outcome) for i in report.items] == [("parked", "resumed")]
    finally:
        fresh.shutdown()
    assert _crash_records(settings) == 0


def test_an_ingest_that_meets_an_outage_after_a_restart_is_an_error(settings, seeded):
    """What was stored before the restart does not make the update look done."""
    import requests

    tickers = [f"T{i}.US" for i in range(9)]
    source = BlockingSource(tickers, hold="T0.US")
    svc = _fresh(settings, source)
    try:
        job = svc.ingest.submit(IngestRequest(kind="prices", source="eodhd", tickers=tickers))
        assert source.waiting.wait(WAIT)
        svc.drain.start(_request(), actor="test")
        source.release.set()
        assert wait_until(lambda: _drained(svc), WAIT)
    finally:
        source.release.set()

    def no_answer(ticker, since=None, until=None):
        raise requests.ConnectTimeout("no answer")

    source.fetch_prices = no_answer  # type: ignore[method-assign]
    fresh = _exit_and_restart(svc, settings, source)
    try:
        assert wait_until(lambda: fresh.runner.store.get(job.id).status == "succeeded", WAIT)
        result = fresh.runner.store.get(job.id).result
        assert (result["tickers_ok"], result["tickers_failed"]) == (1, 8)
        assert (result["status"], result["outage"]) == ("error", True)
    finally:
        fresh.shutdown()


# ---- a lab run (wait): the drain waits for it --------------------------------------------


def test_a_long_job_is_waited_for_then_the_restart_goes_on(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    release = threading.Event()
    started = threading.Event()

    def long_job(params, ctx):
        started.set()
        assert release.wait(WAIT)
        return {"done": True}

    svc.runner.register("test_long", long_job, restart="wait")
    try:
        job = svc.runner.submit("test_long", {})
        assert started.wait(WAIT)
        svc.drain.start(_request(), actor="test")
        ready = svc.drain.readiness()
        assert ready.drain is not None
        assert not _drained(svc)
        release.set()
        assert wait_until(lambda: _drained(svc), WAIT)
        assert svc.runner.store.get(job.id).status == "succeeded"
    finally:
        release.set()
        svc.shutdown()
    assert _crash_records(settings) == 0


def test_a_drain_past_its_deadline_names_the_work_that_held_it(settings, seeded):
    """REQ-OPS-CD-10: the deferral names the blocker. A drain lifted at its
    deadline once ended with only "the drain ended expired" (2026-12-10,
    b4b782a), because the busy items were never stored with the drain."""
    from datetime import UTC, datetime, timedelta

    from stonks.autodeploy.swap import busy_text

    svc = _fresh(settings, FakeDataSource())
    release = threading.Event()
    started = threading.Event()

    def long_job(params, ctx):
        started.set()
        assert release.wait(WAIT)
        return {"done": True}

    svc.runner.register("test_long", long_job, restart="wait")
    try:
        svc.runner.submit("test_long", {})
        assert started.wait(WAIT)
        svc.drain.start(_request(), actor="test")
        assert not _drained(svc)
        later = datetime.now(UTC) + timedelta(minutes=11)
        svc.drain._clock = lambda: later
        status = svc.drain.status()
        assert status is not None and status.state == "expired"
        text = busy_text(status)
        assert text.startswith("still running: "), text
    finally:
        release.set()
        svc.shutdown()


def test_a_cancellable_long_job_parks_when_asked_to_checkpoint(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    started = threading.Event()
    calls: list[str] = []

    def lab_like(params, ctx):
        calls.append("run")
        started.set()
        while True:
            ctx.check_cancelled()
            threading.Event().wait(0.02)

    svc.runner.register("test_lab", lab_like, cancellable=True, restart="wait")
    try:
        job = svc.runner.submit("test_lab", {})
        assert started.wait(WAIT)
        svc.drain.start(_request(long_jobs="checkpoint"), actor="test")
        assert wait_until(lambda: _drained(svc), WAIT)
        parked = svc.runner.store.get(job.id)
        assert parked.status == "queued" and parked.parked
    finally:
        svc.shutdown()
    assert _crash_records(settings) == 0


# ---- Restart: the app leaves by itself (REQ-OPS-CD-42, CD-55, CD-56) --------------------


def test_a_restart_exits_by_itself_once_drained(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    exits = threading.Event()
    svc.drain.exit_hook = exits.set
    started, release = threading.Event(), threading.Event()

    def long_job(params, ctx):
        started.set()
        assert release.wait(WAIT)

    svc.runner.register("test_long", long_job, restart="wait")
    try:
        svc.runner.submit("test_long", {})
        assert started.wait(WAIT)
        request = DrainRequest(origin="console", reason="new disk")
        status = svc.drain.start(request, actor="user:1", exit_when_drained=True)
        # no deadline given: the owner's setting, 10 minutes as shipped
        assert (status.deadline_at - status.started_at).total_seconds() == pytest.approx(600)
        assert not exits.wait(0.3)
        release.set()
        assert exits.wait(WAIT)
        assert svc.drain.status().state == "exiting"  # type: ignore[union-attr]
        with SqliteState(settings.state.path) as state:
            audit = state.sql(
                "SELECT actor, details_json FROM audit_log WHERE action = 'app.restart'"
            )
        assert audit[0]["actor"] == "user:1" and "new disk" in audit[0]["details_json"]
    finally:
        release.set()
        svc.shutdown()


def test_a_plain_drain_never_exits_by_itself(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    exits = threading.Event()
    svc.drain.exit_hook = exits.set
    try:
        svc.drain.start(_request(), actor="test")
        assert wait_until(lambda: _drained(svc), WAIT)
        assert not exits.wait(1.5)
        # and a deploy's drain is not turned into a restart
        with pytest.raises(ConflictError, match="update"):
            svc.drain.start(
                DrainRequest(origin="console", reason="x"), actor="t", exit_when_drained=True
            )
    finally:
        svc.shutdown()


def test_a_restart_is_refused_on_a_server_that_cannot_come_back(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    try:
        with pytest.raises(ConflictError, match="stonks serve"):
            svc.drain.start(
                DrainRequest(origin="cli", reason="x"), actor="t", exit_when_drained=True
            )
        assert svc.drain.status() is None
    finally:
        svc.shutdown()


def test_force_leaves_after_its_grace_and_keeps_the_job(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    exits = threading.Event()
    svc.drain.exit_hook = exits.set
    svc.drain.force_grace_seconds = 0.2
    started = threading.Event()

    def lab_like(params, ctx):
        started.set()
        while True:
            ctx.check_cancelled()
            threading.Event().wait(0.02)

    svc.runner.register("test_lab", lab_like, cancellable=True, restart="wait")
    try:
        job = svc.runner.submit("test_lab", {})
        assert started.wait(WAIT)
        svc.drain.start(
            DrainRequest(origin="console", reason="x"), actor="t", exit_when_drained=True
        )
        assert not exits.wait(0.3)
        with pytest.raises(ValidationError):
            svc.drain.force("stuck", "force restart", actor="t")
        svc.drain.force("stuck", "FORCE RESTART", actor="t")
        assert exits.wait(WAIT)
        assert svc.runner.store.get(job.id).parked
    finally:
        svc.shutdown()
    assert _crash_records(settings) == 0


def test_a_lifted_drain_lets_the_unit_in_hand_go_on(settings, seeded):
    """The restart is called off while a trial runs: the job never stops."""
    svc = _fresh(settings, FakeDataSource())
    started, release = threading.Event(), threading.Event()
    calls: list[str] = []

    def lab_like(params, ctx):
        calls.append("run")
        with ctx.whole_units():
            started.set()
            assert release.wait(WAIT)
        ctx.check_cancelled()
        ctx.check_park(lambda: None)
        return {"done": True}

    svc.runner.register("test_lab", lab_like, cancellable=True, restart="wait")
    try:
        job = svc.runner.submit("test_lab", {})
        assert started.wait(WAIT)
        svc.drain.start(_request(long_jobs="checkpoint"), actor="test")
        svc.drain.cancel("not now")
        release.set()
        assert wait_until(lambda: svc.runner.store.get(job.id).status == "succeeded", WAIT)
        assert calls == ["run"]
    finally:
        release.set()
        svc.shutdown()


def test_a_job_that_parks_after_the_drain_was_lifted_starts_again(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    stopping, release = threading.Event(), threading.Event()
    resumed: list[object] = []

    def slow_stop(params, ctx):
        resumed.append(ctx.resume)
        if ctx.resume is not None:
            return {"done": True}
        while not ctx.park_requested:
            threading.Event().wait(0.01)
        ctx.cursor = {"at": 3}
        try:
            ctx.check_park(lambda: None)
        finally:
            stopping.set()  # on its way out when the drain is lifted
            assert release.wait(WAIT)

    svc.runner.register("test_lab", slow_stop, restart="checkpoint")
    try:
        job = svc.runner.submit("test_lab", {})
        assert wait_until(lambda: bool(resumed), WAIT)
        svc.drain.start(_request(), actor="test")
        assert stopping.wait(WAIT)
        svc.drain.cancel("not now")
        release.set()
        assert wait_until(lambda: svc.runner.store.get(job.id).status == "succeeded", WAIT)
        assert resumed == [None, {"at": 3}]
    finally:
        release.set()
        svc.shutdown()


# ---- a tick: never restarted into ---------------------------------------------------------


def test_a_running_tick_refuses_the_drain(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    try:
        with SqliteState(settings.state.path) as state:
            state.execute(
                "INSERT INTO jobs (id, kind, params_json, status, created_at,"
                " started_at, executor) VALUES ('job_tick1', 'tick', '{}', 'running',"
                " '2026-12-06T10:00:00+00:00', '2026-12-06T10:00:00+00:00', 'worker')"
            )
        with pytest.raises(DrainRefused, match="trading run"):
            svc.drain.start(_request(), actor="test")
        status = svc.drain.status()
        assert status is not None and status.state == "refused"
        assert not svc.runner.holding  # nothing was held
        with SqliteState(settings.state.path) as state:
            state.execute("UPDATE jobs SET status='succeeded' WHERE id='job_tick1'")
        assert svc.drain.start(_request(), actor="test").state in ("draining", "drained")
    finally:
        svc.shutdown()
    assert _crash_records(settings) == 0


# ---- the other hard blockers (REQ-OPS-CD-8, REQ-OPS-DEP-17) ------------------------------


def _approved_ticket(settings, *, minutes_to_window: int = 0) -> None:
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    opens = now + timedelta(minutes=minutes_to_window)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO order_tickets (id, portfolio_id, as_of, client_id, ticker, side,"
            " quantity, order_json, status, submit_after, expires_at, created_at, updated_at)"
            " VALUES ('tkt_0000aaaa', 'pf_default', ?, 'tkt-c1', 'AAA.US', 'buy', 1, '{}',"
            " 'approved', ?, ?, ?, ?)",
            [
                now.date().isoformat(),
                opens.isoformat(),
                (opens + timedelta(hours=1)).isoformat(),
                now.isoformat(),
                now.isoformat(),
            ],
        )


def test_approved_tickets_in_their_submit_window_refuse_the_drain(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    try:
        _approved_ticket(settings, minutes_to_window=5)
        with pytest.raises(DrainRefused, match="submit window"):
            svc.drain.start(_request(), actor="test")
        [blocker] = [b for b in svc.drain.blockers() if b.kind == "submit_window"]
        assert blocker.hard
    finally:
        svc.shutdown()


def test_a_trading_job_due_soon_refuses_the_drain(settings, seeded, monkeypatch):
    """REQ-OPS-CD-50: from ``trading_lead_minutes`` before the job on."""
    from datetime import UTC, datetime, timedelta

    from stonks.app.schedule import ScheduleService

    lead = timedelta(minutes=settings.deploy.trading_lead_minutes)
    due = datetime.now(UTC) + lead + timedelta(minutes=5)
    monkeypatch.setattr(ScheduleService, "next_trading_fire", lambda self, now=None: ("tick", due))
    svc = _fresh(settings, FakeDataSource())
    try:
        assert not svc.drain.blockers()
        due -= timedelta(minutes=10)
        [blocker] = svc.drain.blockers()
        assert blocker.kind == "trading_due" and blocker.hard
        with pytest.raises(DrainRefused, match="is due at"):
            svc.drain.start(_request(), actor="test")
    finally:
        svc.shutdown()


def test_tickets_whose_window_opens_later_do_not_block(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    try:
        _approved_ticket(settings, minutes_to_window=120)
        assert not [b for b in svc.drain.blockers() if b.kind == "submit_window"]
    finally:
        svc.shutdown()


def test_a_running_intraday_engine_refuses_the_drain(settings, seeded):
    from filelock import FileLock

    from stonks.engine.control import EngineControl
    from stonks.engine.settings import control_dir_for

    settings.engine.enabled = True
    svc = _fresh(settings, FakeDataSource())
    control = EngineControl(control_dir_for(settings.engine, settings.state.path))
    control.lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(control.lock_path, timeout=0.0)
    lock.acquire()
    try:
        with pytest.raises(DrainRefused, match="intraday engine"):
            svc.drain.start(_request(), actor="test")
        lock.release()
        assert svc.drain.start(_request(), actor="test").state in ("draining", "drained")
    finally:
        if lock.is_locked:
            lock.release()
        svc.shutdown()


def test_a_restore_refuses_the_drain(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    try:
        with SqliteState(settings.state.path) as state:
            state.execute(
                "INSERT INTO jobs (id, kind, params_json, status, created_at,"
                " started_at, executor) VALUES ('job_rst1', 'backup_restore', '{}', 'running',"
                " '2026-12-06T10:00:00+00:00', '2026-12-06T10:00:00+00:00', 'worker')"
            )
        with pytest.raises(DrainRefused, match="restore"):
            svc.drain.start(_request(), actor="test")
    finally:
        svc.shutdown()


def test_a_running_backup_is_a_soft_blocker_named_in_readiness(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    release = threading.Event()
    started = threading.Event()

    def slow_backup(params, ctx):
        started.set()
        assert release.wait(WAIT)
        return {}

    svc.runner.register("backup", slow_backup, restart="wait")
    try:
        svc.runner.submit("backup", {})
        assert started.wait(WAIT)
        kinds = [(b.kind, b.hard) for b in svc.drain.readiness().blockers]
        assert ("backup", False) in kinds
        assert not svc.drain.blockers()  # soft: a drain still starts
    finally:
        release.set()
        svc.shutdown()


def test_an_admin_override_with_a_reason_drains_past_hard_blockers_and_is_audited(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    try:
        _approved_ticket(settings)
        with pytest.raises(DrainRefused):
            svc.drain.start(_request(override_reason="   "), actor="user:ada")
        status = svc.drain.start(
            _request(override_reason="security fix, tickets checked by hand"), actor="user:ada"
        )
        assert status.state in ("draining", "drained")
        assert wait_until(lambda: _drained(svc), WAIT)  # the overridden blocker never cancels
        with SqliteState(settings.state.path) as state:
            [row] = state.sql(
                "SELECT actor, details_json FROM audit_log WHERE action = 'app.drain_override'"
            )
        assert row["actor"] == "user:ada"
        assert "security fix" in row["details_json"] and "submit_window" in row["details_json"]
    finally:
        svc.shutdown()


def test_a_trading_run_coming_due_cancels_the_drain(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    release = threading.Event()

    def long_job(params, ctx):
        assert release.wait(WAIT)

    svc.runner.register("test_long", long_job, restart="wait")
    try:
        svc.runner.submit("test_long", {})
        svc.drain.start(_request(), actor="test")
        with SqliteState(settings.state.path) as state:
            state.execute(
                "INSERT INTO jobs (id, kind, params_json, status, created_at,"
                " started_at, executor) VALUES ('job_tick2', 'tick', '{}', 'running',"
                " '2026-12-06T10:00:00+00:00', '2026-12-06T10:00:00+00:00', 'worker')"
            )
        status = svc.drain.status()
        assert status is not None and status.state == "cancelled"
        assert not svc.runner.holding
    finally:
        release.set()
        svc.shutdown()


# ---- orders and exits --------------------------------------------------------------------


def test_orders_are_refused_while_draining_and_open_after(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    try:
        svc.drain.start(_request(), actor="test")
        with pytest.raises(ConflictError, match="updating"), svc.order_gate.send():
            pass
        svc.drain.cancel("changed my mind")
        with svc.order_gate.send():
            pass
    finally:
        svc.shutdown()


def test_an_order_being_sent_holds_the_drain_until_its_answer_is_stored(settings, seeded):
    """REQ-OPS-CD-51: the send in progress finishes before ``drained``."""
    svc = _fresh(settings, FakeDataSource())
    try:
        with svc.order_gate.send():
            svc.drain.start(_request(), actor="test")
            status = svc.drain.status()
            assert status is not None and status.state == "draining"
            assert any(i.participant == "orders" and i.state == "busy" for i in status.items)
        assert wait_until(lambda: _drained(svc), WAIT)
    finally:
        svc.shutdown()


def test_exit_only_when_drained_and_never_undrained_once_exiting(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    release = threading.Event()
    svc.runner.register("test_long", lambda p, c: release.wait(WAIT), restart="wait")
    try:
        svc.runner.submit("test_long", {})
        svc.drain.exit_hook = lambda: None
        svc.drain.start(_request(), actor="test")
        with pytest.raises(ConflictError, match="only when drained"):
            svc.drain.exit()
        release.set()
        assert wait_until(lambda: _drained(svc), WAIT)
        svc.drain.exit()
        with pytest.raises(ConflictError, match="cannot be undrained"):
            svc.drain.cancel("too late")
    finally:
        release.set()
        svc.shutdown()


def test_a_drained_app_nobody_exits_expires_and_resumes(settings, seeded):
    svc = _fresh(settings, FakeDataSource())
    try:
        svc.drain.start(
            DrainRequest(origin="deploy", reason="t", deadline_s=600, expiry_s=60), actor="t"
        )
        assert wait_until(lambda: _drained(svc), WAIT)
        job = svc.backups.submit()
        assert svc.runner.store.get(job.id).held
        from datetime import UTC, datetime, timedelta

        later = datetime.now(UTC) + timedelta(minutes=5)
        svc.drain._clock = lambda: later
        status = svc.drain.status()
        assert status is not None and status.state == "expired"
        assert wait_until(lambda: svc.runner.store.get(job.id).status == "succeeded", WAIT)
    finally:
        svc.shutdown()


# ---- a chat stream: paused at an event boundary --------------------------------------------


def test_a_chat_stream_pauses_between_events_with_a_marker():
    from stonks.api.routers.assistant import _pausable, _Paused
    from stonks.app.drain_gates import ChatStreams

    streams = ChatStreams()
    closed: list[bool] = []

    async def events():
        try:
            for n in range(100):
                yield n
                await asyncio.sleep(0)
        finally:
            closed.append(True)

    async def consume():
        seen = []
        async for event in _pausable(events(), streams, "c1"):  # type: ignore[arg-type]
            seen.append(event)
            if event == 2:
                streams.begin_drain(0)
                streams.tick()
        return seen

    seen = asyncio.run(consume())
    assert seen[:3] == [0, 1, 2]
    assert isinstance(seen[-1], _Paused)
    assert len(seen) <= 5
    assert closed == [True]
    assert streams.live() == []


# ---- the backfill: its unit finishes, then it parks and comes back ------------------------


@pytest.fixture
def paid(settings):
    settings.ensure.plans["eodhd"] = "all_in_one"
    settings.ingest.backfill.run_in_app = True
    settings.ingest.backfill.requests_per_minute = 1000
    settings.ingest.backfill.network_threads = 1
    return settings


def test_a_backfill_finishes_its_unit_parks_and_resumes_after_the_restart(paid, monkeypatch):
    from stonks.app.backfill_job import BackfillStartRequest
    from stonks.ingest.backfill.phases.daily import DailyPhase
    from stonks.ingest.backfill.state import BackfillState
    from tests.integration.app.test_backfill_job import BlockingVendor
    from tests.integration.test_backfill_runner import FakeVendor

    monkeypatch.setattr(DailyPhase, "batch_size", 1)
    vendor = BlockingVendor({"AAA.US"})
    svc = Services.create(AppContext(paid))
    svc.backfill.use_source(lambda: vendor)
    svc.start()
    try:
        svc.backfill.start(BackfillStartRequest(phases=["symbols", "daily"]))
        assert vendor.waiting.wait(WAIT)
        svc.drain.start(_request(), actor="test")
        status = svc.drain.status()
        assert status is not None and status.state == "draining"
        assert any(i.participant == "backfill" and i.state == "busy" for i in status.items)
        vendor.release.set()  # the unit in flight finishes and is stored
        assert wait_until(lambda: _drained(svc), WAIT)
        status = svc.drain.status()
        assert any(i.participant == "backfill" and i.state == "parked" for i in status.items)
        with SqliteState(paid.state.path) as sqlite:
            state = BackfillState(sqlite)
            assert state.in_flight("daily") == []
            assert state.summary()["daily"].remaining > 0
        svc.drain.exit_hook = lambda: None
        svc.drain.exit()
    finally:
        vendor.release.set()
        svc.shutdown()

    fresh = Services.create(AppContext(paid))
    fresh.backfill.use_source(lambda: FakeVendor())
    fresh.start()
    try:
        fresh.backfill.start_hosted()  # the wish stayed "running"
        fresh.drain.resume_after_start(background=False)
        assert fresh.backfill.wait(WAIT)
        assert fresh.backfill.status().state == "finished"
        report = fresh.drain.resume_report()
        assert report is not None
        assert [(i.kind, i.outcome) for i in report.items] == [("backfill", "resumed")]
    finally:
        fresh.shutdown()
    with SqliteState(paid.state.path) as sqlite:
        rows = sqlite.sql("SELECT COUNT(*) AS n FROM backfill_units WHERE crashes > 0")
        assert int(rows[0]["n"]) == 0  # no crash record
        assert BackfillState(sqlite).summary()["daily"].remaining == 0
    assert _crash_records(paid) == 0


# ---- every job kind says what a restart does to it -----------------------------------------


def test_every_job_kind_declares_a_restart_policy(settings, seeded):
    svc = Services.create(AppContext(settings, source_factory=FakeDataSource))
    try:
        missing = [k for k in svc.runner.kinds if svc.runner.restart_policy(k) is None]
        assert missing == []
    finally:
        svc.shutdown()


def test_only_ticks_and_restores_escape_the_time_limit(settings, seeded):
    """REQ-QUAL-RES-7: every other background job stops past its limit."""
    svc = Services.create(AppContext(settings, source_factory=FakeDataSource))
    try:
        assert svc.runner.unlimited_kinds == ["backup_restore", "tick"]
    finally:
        svc.shutdown()


def test_every_drain_participant_module_builds(settings, seeded):
    from stonks.app.drain_participants import participant_names

    svc = _fresh(settings, FakeDataSource())
    try:
        names = {p.name for p in svc.drain.participants}
        assert {"jobs", "scheduler", "backfill", "blockers", "notify"} <= names
        assert len(participant_names()) >= len(names)
    finally:
        svc.shutdown()


# ---- Windows ends the session (REQ-OPS-CD-61) ------------------------------------------


def test_a_session_end_parks_what_it_can_and_records_the_pc_not_a_crash(settings, seeded):
    from stonks.app.session_end import CTRL_SHUTDOWN_EVENT, INTERRUPTED_BY_PC, SessionEnd

    svc = _fresh(settings, FakeDataSource())
    started = threading.Event()
    release = threading.Event()

    def lab_like(params, ctx):
        started.set()
        while True:
            ctx.check_cancelled()
            threading.Event().wait(0.02)

    def plain(params, ctx):
        started.set()
        assert release.wait(WAIT)
        return {"done": True}

    svc.runner.register("test_lab", lab_like, cancellable=True, restart="wait")
    svc.runner.register("test_plain", plain, restart="wait")
    exits: list[bool] = []
    svc.drain.exit_hook = lambda: exits.append(True)
    try:
        parked_job = svc.runner.submit("test_lab", {})
        assert started.wait(WAIT)
        started.clear()
        busy_job = svc.runner.submit("test_plain", {})
        assert started.wait(WAIT)
        end = SessionEnd(svc.drain, settings, budget_s=3.0, poll_s=0.05)
        assert end.handle(CTRL_SHUTDOWN_EVENT) is True
        assert exits == [True]
        parked = svc.runner.store.get(parked_job.id)
        assert parked.status == "queued" and parked.parked
        busy = svc.runner.store.get(busy_job.id)
        assert busy.status == "interrupted" and busy.error == INTERRUPTED_BY_PC
        with SqliteState(settings.state.path) as state:
            [row] = state.sql("SELECT origin, reason, state FROM app_drain")
        assert (row["origin"], row["reason"], row["state"]) == (
            "windows",
            INTERRUPTED_BY_PC,
            "exiting",
        )
    finally:
        release.set()
        svc.shutdown(wait=True)
    fresh = _fresh(settings, FakeDataSource())
    fresh.runner.register("test_lab", lambda params, ctx: {"done": True}, cancellable=True)
    fresh.runner.register("test_plain", plain, restart="wait")
    try:
        fresh.drain.resume_after_start(background=False)
        report = fresh.drain.resume_report()
        assert report is not None and report.drain_id is not None
        assert [i.paused_as for i in report.items] == ["parked"]
        # the busy job keeps the PC's words, never the crash sentence
        assert fresh.runner.store.get(busy_job.id).error == INTERRUPTED_BY_PC
    finally:
        fresh.shutdown()
