"""Control of the in-app backfill: it pauses itself on a full disk
(REQ-DATA-BF-15), every start, pause, resume and retry is audited with who
and why (REQ-DATA-BF-14), and failed units are listed and retried
(REQ-DATA-BF-12). A fake vendor, no network."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from stonks.accounts import Scope
from stonks.api import create_app
from stonks.app.backfill_job import BackfillStartRequest
from stonks.app.errors import ConflictError
from stonks.app.system_settings import SystemSettingChange, SystemSettingsService
from stonks.config_overrides import OverrideStore
from stonks.ingest.backfill.pulse import read_pulse
from stonks.ingest.backfill.service import low_disk_watch
from stonks.ingest.backfill.state import BackfillState, UnitSpec
from stonks.ops.disk import GB, DiskSpace
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.app.conftest import AUTH, LOOPBACK
from tests.integration.app.test_backfill_job import (
    PHASES,
    WAIT,
    BlockingVendor,
    FakeVendor,
    _services,
    one_ticker_batches,
    paid,
)
from tests.integration.test_insider_lines import FIRST, SALES, report, store_as_before

__all__ = ["one_ticker_batches", "paid"]


class _Disk:
    free = 2000 * GB

    def __call__(self, path: object) -> DiskSpace:
        return DiskSpace(total=4000 * GB, free=self.free)


@pytest.fixture
def disk(monkeypatch) -> _Disk:
    fake = _Disk()
    monkeypatch.setattr("stonks.ops.disk.disk_space", fake)
    return fake


def _audit(settings) -> list[tuple[str, str, dict]]:
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT actor, action, details_json FROM audit_log"
            " WHERE action LIKE 'backfill.%' ORDER BY id"
        )
    return [(r["actor"], r["action"], json.loads(r["details_json"])) for r in rows]


def _fail(settings, phase: str, key: str, error: str) -> None:
    with SqliteState(settings.state.path) as sqlite:
        state = BackfillState(sqlite)
        state.add_units(phase, [UnitSpec(key, "US")])
        unit = next(u for u in state.next_units(phase, 50) if u.key == key)
        state.mark_failure(unit, error=error, calls=1, max_attempts=1, backoff=timedelta(0))


# ---- the disk floor ---------------------------------------------------------------------


def test_it_pauses_itself_when_the_disk_fills_and_waits_for_an_admin(paid, disk):
    vendor = BlockingVendor({"BBB.US"})
    svc = _services(paid, vendor)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert vendor.waiting.wait(WAIT)
        disk.free = 10 * GB
        vendor.release.set()
        assert svc.backfill.wait(WAIT)
        view = svc.backfill.status()
        assert (view.state, view.paused, view.last_stop) == ("paused", True, "disk")
        assert view.detail is not None and "10.0 GB free" in view.detail
        assert "at least 15% and 20.0 GB free" in view.detail
        pulse = read_pulse(paid.state.path)
        assert pulse is not None and not pulse.running  # paused, never stalled
        assert _audit(paid)[-1][:2] == ("service:backfill", "backfill.pause")
        assert "10.0 GB free" in _audit(paid)[-1][2]["reason"]
        with pytest.raises(ConflictError, match=r"10\.0 GB free"):
            svc.backfill.resume(actor="user:1", reason="try")
    finally:
        vendor.release.set()
        svc.shutdown()

    # room again, and a restart with auto start on: still paused, still says why
    disk.free = 2000 * GB
    paid.ingest.backfill.auto_start = True
    svc = _services(paid, FakeVendor())
    try:
        svc.backfill.start_hosted()
        view = svc.backfill.status()
        assert (view.state, view.running, view.last_stop) == ("paused", False, "disk")
        assert view.detail is not None and "10.0 GB free" in view.detail
        svc.backfill.resume(actor="user:1", reason="freed 2 TB")
        assert svc.backfill.wait(WAIT)
        assert svc.backfill.status().state == "finished"
    finally:
        svc.shutdown()


def _set_floor(svc, percent: float) -> None:
    SystemSettingsService(svc.context).change(
        Scope.service("test"),
        "production.health.min_free_disk_pct",
        SystemSettingChange(value=percent, reason="room is fine"),
    )


def test_a_floor_an_admin_lowers_while_it_runs_counts_at_once(paid, disk):
    """8% free is under the shipped 15%, and over the 5% set while it runs.
    The health report and the backfill read the same value."""
    vendor = BlockingVendor({"BBB.US"})
    svc = _services(paid, vendor)

    def healthy() -> bool:
        report = svc.operations.health_report()
        return next(c.ok for c in report.checks if c.name == "disk_space")

    disk.free = 320 * GB
    try:
        assert not healthy()
        disk.free = 2000 * GB
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert vendor.waiting.wait(WAIT)
        _set_floor(svc, 5)
        disk.free = 320 * GB
        assert healthy()
        vendor.release.set()
        assert svc.backfill.wait(WAIT)
        assert svc.backfill.status().state == "finished"
    finally:
        vendor.release.set()
        svc.shutdown()


def test_a_floor_an_admin_raises_while_it_runs_pauses_it(paid, disk):
    disk.free = 800 * GB  # 20%
    vendor = BlockingVendor({"BBB.US"})
    svc = _services(paid, vendor)
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert vendor.waiting.wait(WAIT)
        _set_floor(svc, 30)
        vendor.release.set()
        assert svc.backfill.wait(WAIT)
        view = svc.backfill.status()
        assert (view.state, view.last_stop) == ("paused", "disk")
        assert view.detail is not None and "at least 30%" in view.detail
    finally:
        vendor.release.set()
        svc.shutdown()


def test_the_standalone_run_reads_a_changed_floor(paid, disk, monkeypatch):
    disk.free = 320 * GB  # 8%
    with SqliteState(paid.state.path) as state:
        state.migrate()
    low_disk = low_disk_watch(paid)
    assert low_disk() is not None
    with SqliteState(paid.state.path) as state:
        store = OverrideStore(state)
        store.set("production.health.min_free_disk_pct", 5, actor="user:1", reason="room is fine")
    assert low_disk() is None

    def locked(_path: object) -> dict:
        raise OSError("database is locked")

    # a state file that cannot be read keeps the last value read
    monkeypatch.setattr("stonks.config_overrides.store.load_override_values", locked)
    assert low_disk() is None


# ---- who and why ------------------------------------------------------------------------


def test_every_control_is_audited_with_actor_and_reason(paid, disk):
    vendor = BlockingVendor({"AAA.US"})
    app = create_app(paid)
    svc = app.state.services
    svc.backfill.use_source(lambda: vendor)
    with TestClient(app, client=LOOPBACK, headers=AUTH, base_url="http://127.0.0.1") as client:

        def post(action: str, **body):
            return client.post(f"/api/ingest/backfill/{action}", json=body)

        for action in ("start", "pause", "resume", "retry"):
            assert post(action).status_code == 422, action
            assert post(action, reason="  ").status_code == 422, action
        assert _audit(paid) == []

        started = post("start", phases=PHASES, reason="first fill")
        assert started.status_code == 202, started.text
        assert vendor.waiting.wait(WAIT)
        assert post("start", phases=PHASES, reason="again").status_code == 409
        assert post("pause", reason="quiet evening").status_code == 200
        vendor.release.set()
        assert svc.backfill.wait(WAIT)
        assert post("pause", reason="twice").status_code == 200  # paused already: no row
        assert post("resume", reason="night").status_code == 200
        assert svc.backfill.wait(WAIT)
        assert post("retry", phases=["daily"], reason="vendor is back").json() == {
            "units": 0,
            "phases": ["daily"],
        }
        assert post("retry", phases=["nope"], reason="x").status_code == 422
    rows = _audit(paid)
    assert [(action, d.get("reason")) for _, action, d in rows] == [
        ("backfill.start", "first fill"),
        ("backfill.pause", "quiet evening"),
        ("backfill.resume", "night"),
        ("backfill.retry", "vendor is back"),
    ]
    assert all(actor and actor != "service:app" for actor, _, _ in rows)
    assert rows[0][2]["phases"] == PHASES


# ---- failed units -----------------------------------------------------------------------


def test_failed_units_are_listed_and_retried_per_phase(paid, disk):
    with TestClient(
        create_app(paid), client=LOOPBACK, headers=AUTH, base_url="http://127.0.0.1"
    ) as client:
        _fail(paid, "daily", "AAA.US", "HTTP 500 from the vendor")
        _fail(paid, "news", "BBB.US", "timed out")
        page = client.get("/api/ingest/backfill/failed").json()
        assert page["total"] == 2
        assert page["items"][0] | {"failed_at": None} == {
            "phase": "daily",
            "title": page["items"][0]["title"],
            "unit": "AAA.US",
            "exchange": "US",
            "error": "HTTP 500 from the vendor",
            "attempts": 1,
            "crashes": 0,
            "failed_at": None,
        }
        only = client.get("/api/ingest/backfill/failed", params={"phase": "news"}).json()
        assert [i["unit"] for i in only["items"]] == ["BBB.US"]
        assert client.get("/api/ingest/backfill/failed?phase=nope").status_code == 422

        body = {"phases": ["daily"], "reason": "vendor is back"}
        assert client.post("/api/ingest/backfill/retry", json=body).json()["units"] == 1
        left = client.get("/api/ingest/backfill/failed").json()
        assert [i["phase"] for i in left["items"]] == ["news"]


def test_a_retry_while_it_runs_is_picked_up_before_it_ends(paid, disk):
    """The phase is already behind the run when its failed unit gets new
    attempts: the run goes back to it instead of finishing without it."""
    vendor = BlockingVendor({"AAA.US"})
    svc = _services(paid, vendor)
    first = PHASES[0]
    try:
        svc.backfill.start(BackfillStartRequest(phases=PHASES))
        assert vendor.waiting.wait(WAIT)
        with SqliteState(paid.state.path) as sqlite:
            changed = sqlite.execute(
                "UPDATE backfill_units SET status = 'failed' WHERE phase = ? AND status = 'done'",
                [first],
            )
            assert changed.rowcount > 0
        assert svc.backfill.retry([first]).units > 0
        vendor.release.set()
        assert svc.backfill.wait(WAIT)
        view = svc.backfill.status()
        phase = next(p for p in view.phases if p.phase == first)
        assert (view.state, phase.failed, phase.retry) == ("finished", 0, 0)
    finally:
        vendor.release.set()
        svc.shutdown()


# ---- a phase that runs on request only --------------------------------------------------


def test_the_preview_of_a_repair_reads_the_lake_and_starts_nothing(paid, disk):
    with DuckDBLake(paid.lake.path) as lake:
        lake.migrate()
        store_as_before(lake, report(1, FIRST, SALES))
    with TestClient(
        create_app(paid), client=LOOPBACK, headers=AUTH, base_url="http://127.0.0.1"
    ) as client:
        path = "/api/ingest/backfill/preview"
        body = client.get(path, params={"phase": "insider_lines"}).json()
        # one stored row of one ticker: its report and the ticker's list of them
        assert (body["units"], body["rows"], body["requests"]) == (1, 1, 2)
        assert "insider trades" in body["title"]
        assert client.get(path, params={"phase": "edgar"}).status_code == 422
        assert client.get(path, params={"phase": "nope"}).status_code == 422
        assert client.get("/api/ingest/backfill/status").json()["state"] in ("idle", "off")
    assert _audit(paid) == []
