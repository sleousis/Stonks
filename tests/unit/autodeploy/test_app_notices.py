"""The app client, notices and the health gate (REQ-OPS-CD-9, CD-18,
CD-20, CD-29, CD-58)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from stonks.autodeploy.app_client import AppClient, AppRefused, AppUnavailable, BackupFailed
from stonks.autodeploy.contract import (
    DeployNotice,
    DrainRequest,
    LauncherStatus,
    Migrations,
    ReleasePointer,
    ResumeItem,
    ResumeReport,
    Roster,
    RosterEntry,
)
from stonks.autodeploy.files import write_json
from stonks.autodeploy.gate import HealthGate
from stonks.autodeploy.http import HttpUnavailable
from stonks.autodeploy.notices import Notifier, notice_text, resume_lines

from .fakes import T0, FakeClock, FakeHttp, json_response

BASE = "http://127.0.0.1:8001"


def _client(http: FakeHttp) -> AppClient:
    return AppClient(http, BASE, "deploy-token")


def test_readiness_sends_the_machine_token_and_parses() -> None:
    """REQ-OPS-CD-9."""
    http = FakeHttp()
    http.on(
        "GET",
        f"{BASE}/api/deploy/readiness",
        json_response(
            200,
            {
                "sha": "abc",
                "blockers": [{"kind": "tick", "label": "tick running", "hard": True}],
                "migrations": {"state": [1, 2]},
            },
        ),
    )
    ready = _client(http).readiness()
    assert ready.sha == "abc" and ready.blockers[0].hard
    assert ready.migrations.all() == {"state:1", "state:2"}
    assert http.requests[0]["headers"]["Authorization"] == "Bearer deploy-token"


def test_no_answer_is_unavailable_and_409_is_refused() -> None:
    """REQ-OPS-CD-9: no answer within 10 s from a running app counts as busy."""
    http = FakeHttp()
    http.on("GET", f"{BASE}/api/deploy/readiness", HttpUnavailable("timed out"))
    with pytest.raises(AppUnavailable):
        _client(http).readiness()
    http.on(
        "POST", f"{BASE}/api/ops/drain", json_response(409, {"detail": "a tick is due at 15:30"})
    )
    with pytest.raises(AppRefused, match="tick is due"):
        _client(http).drain(DrainRequest(origin="deploy", reason="x"))


def test_backup_waits_for_the_job_and_verifies() -> None:
    """REQ-OPS-CD-18: through the deploy routes the deploy token may call."""
    http = FakeHttp()
    clock = FakeClock()
    http.on(
        "POST", f"{BASE}/api/deploy/backup", json_response(202, {"id": "j1", "status": "queued"})
    )
    states = iter(
        [
            {"id": "j1", "status": "running"},
            {"id": "j1", "status": "succeeded", "backup_id": "b1"},
        ]
    )
    http.on("GET", f"{BASE}/api/deploy/backup/j1", lambda *a: json_response(200, next(states)))
    http.on(
        "POST",
        f"{BASE}/api/deploy/backup/j1/verify",
        json_response(200, {"backup_id": "b1", "ok": True, "problems": []}),
    )
    assert _client(http).backup(clock, drain_id="d1", timeout_s=600) == "b1"
    assert all("/api/backups" not in r["url"] for r in http.requests)
    http.on(
        "POST",
        f"{BASE}/api/deploy/backup/j1/verify",
        json_response(200, {"backup_id": "b1", "ok": False, "problems": ["checksum"]}),
    )
    states = iter([{"id": "j1", "status": "succeeded", "backup_id": "b1"}])
    with pytest.raises(BackupFailed, match="checksum"):
        _client(http).backup(clock, drain_id=None, timeout_s=600)


def _finished_job(http: FakeHttp, job: dict) -> None:
    http.on("POST", f"{BASE}/api/deploy/backup", json_response(202, {"id": "j1"}))
    http.on("GET", f"{BASE}/api/deploy/backup/j1", json_response(200, job))
    http.on("POST", f"{BASE}/api/deploy/backup/j1/verify", HttpUnavailable("must not be called"))


def test_an_older_app_is_not_asked_to_verify_and_the_deployer_checks_on_disk() -> None:
    """REQ-OPS-CD-18: an older app (no ``progress_at``) verifies inside one
    request and is cut at 120 s (2026-12-15). The deployer checks the stored backup itself and keeps
    the app drained by asking for the job meanwhile."""
    http, clock = FakeHttp(), FakeClock()
    _finished_job(http, {"id": "j1", "status": "succeeded", "backup_id": "b1"})
    checked: list[str] = []
    told: list[int] = []

    def on_disk(backup_id: str, keep_drained) -> None:
        checked.append(backup_id)
        before = len(http.requests)
        keep_drained()
        assert http.requests[before]["url"] == f"{BASE}/api/deploy/backup/j1"

    got = _client(http).backup(
        clock, drain_id="d1", timeout_s=600, on_wait=lambda: told.append(1), verify=on_disk
    )
    assert got == "b1" and checked == ["b1"] and told == [1]
    assert not any(r["url"].endswith("/verify") for r in http.requests)


def test_a_failed_check_on_disk_fails_the_backup() -> None:
    http = FakeHttp()
    _finished_job(http, {"id": "j1", "status": "succeeded", "backup_id": "b1"})

    def on_disk(backup_id: str, keep_drained) -> None:
        raise BackupFailed(f"backup {backup_id} failed verification: checksum")

    with pytest.raises(BackupFailed, match="checksum"):
        _client(http).backup(FakeClock(), drain_id="d1", timeout_s=600, verify=on_disk)


def test_an_app_that_confirms_its_jobs_check_is_asked_as_before() -> None:
    """An app that says when its job last moved answers its verify from the
    check the job made before storing the backup: nothing is read twice."""
    http = FakeHttp()
    _finished_job(http, {"id": "j1", "status": "succeeded", "backup_id": "b1", "progress_at": "t9"})
    http.on(
        "POST",
        f"{BASE}/api/deploy/backup/j1/verify",
        json_response(200, {"backup_id": "b1", "ok": True, "problems": []}),
    )

    def on_disk(backup_id: str, keep_drained) -> None:
        raise AssertionError("not needed")

    assert _client(http).backup(FakeClock(), drain_id=None, timeout_s=600, verify=on_disk) == "b1"


def test_a_failed_backup_job_names_its_error() -> None:
    http = FakeHttp()
    http.on(
        "POST", f"{BASE}/api/deploy/backup", json_response(202, {"id": "j2", "status": "queued"})
    )
    http.on(
        "GET",
        f"{BASE}/api/deploy/backup/j2",
        json_response(200, {"id": "j2", "status": "failed", "error": "disk full"}),
    )
    with pytest.raises(BackupFailed, match="disk full"):
        _client(http).backup(FakeClock(), drain_id=None, timeout_s=600)


def _job(http: FakeHttp, answers) -> None:
    http.on("POST", f"{BASE}/api/deploy/backup", json_response(202, {"id": "j3"}))
    http.on("GET", f"{BASE}/api/deploy/backup/j3", lambda *a: json_response(200, answers()))
    http.on(
        "POST",
        f"{BASE}/api/deploy/backup/j3/verify",
        json_response(200, {"backup_id": "b3", "ok": True, "problems": []}),
    )


def test_a_slow_backup_that_moves_is_waited_for() -> None:
    """REQ-OPS-CD-18: judged by its progress, not by one fixed hour."""
    http, clock = FakeHttp(), FakeClock()

    def answers():
        if clock.slept >= 5000:
            return {"id": "j3", "status": "succeeded", "backup_id": "b3", "progress_at": "end"}
        return {"id": "j3", "status": "running", "progress_at": f"{clock.slept // 500}"}

    _job(http, answers)
    told: list[float] = []
    got = _client(http).backup(
        clock,
        drain_id="d1",
        timeout_s=7200,
        stall_s=600,
        on_wait=lambda: told.append(clock.slept),
    )
    assert got == "b3"
    assert len(told) == 5000 // 60  # the deployer's state file stays fresh


def test_a_backup_that_stands_still_is_given_up_early() -> None:
    http, clock = FakeHttp(), FakeClock()
    _job(http, lambda: {"id": "j3", "status": "running", "progress_at": "t1"})
    with pytest.raises(BackupFailed, match="no progress for 10 min"):
        _client(http).backup(clock, drain_id="d1", timeout_s=7200, stall_s=600)
    assert clock.slept < 700


def test_a_backup_that_moves_for_ever_ends_at_the_upper_limit() -> None:
    http, clock = FakeHttp(), FakeClock()
    _job(http, lambda: {"id": "j3", "status": "running", "progress_at": str(clock.slept)})
    with pytest.raises(BackupFailed, match="did not finish within 7200 s"):
        _client(http).backup(clock, drain_id="d1", timeout_s=7200, stall_s=600)


def test_an_older_app_that_names_no_progress_gets_the_whole_limit() -> None:
    http, clock = FakeHttp(), FakeClock()
    _job(http, lambda: {"id": "j3", "status": "running"})
    with pytest.raises(BackupFailed, match="did not finish within 3600 s"):
        _client(http).backup(clock, drain_id="d1", timeout_s=3600, stall_s=600)


def test_preparing_waits_for_the_job_and_skips_an_app_without_it() -> None:
    http, clock = FakeHttp(), FakeClock()
    http.on("GET", f"{BASE}/api/deploy/backup/p1", json_response(200, {"status": "succeeded"}))
    http.on(
        "POST", f"{BASE}/api/deploy/backup/prepare", json_response(202, {"id": "p1", "status": "q"})
    )
    assert _client(http).prepare_backup(clock, timeout_s=600, stall_s=60) is True
    for status in (404, 405):
        http.on("POST", f"{BASE}/api/deploy/backup/prepare", json_response(status, {}))
        assert _client(http).prepare_backup(clock, timeout_s=600, stall_s=60) is False
    http.on("POST", f"{BASE}/api/deploy/backup/prepare", HttpUnavailable("gone"))
    with pytest.raises(BackupFailed, match="could not be prepared"):
        _client(http).prepare_backup(clock, timeout_s=600, stall_s=60)


def _notifier(tmp_path: Path, http: FakeHttp, app: AppClient) -> Notifier:
    return Notifier(
        home=tmp_path,
        app=app,
        http=http,
        env=lambda: {"STONKS_TELEGRAM_BOT_TOKEN": "bot-secret"},
        now=lambda: T0,
    )


def _notice(kind: str = "started") -> DeployNotice:
    return DeployNotice(deploy_id="dep-1", kind=kind, sha="abc", text="Stonks is updating.")  # type: ignore[arg-type]


def test_notice_through_the_app_once(tmp_path: Path) -> None:
    """REQ-OPS-CD-29: each notice once."""
    http = FakeHttp()
    http.on("POST", f"{BASE}/api/deploy/notice", json_response(200, {}))
    notifier = _notifier(tmp_path, http, _client(http))
    assert notifier.send(_notice()) == "app"
    assert notifier.send(_notice()) == "duplicate"
    assert len(http.requests) == 1


def test_app_down_sends_telegram_from_the_roster_and_queues_push(tmp_path: Path) -> None:
    """REQ-OPS-CD-29: the deployer alerts while the app is down."""
    http = FakeHttp()
    http.on("POST", f"{BASE}/", HttpUnavailable("refused"))
    http.on("POST", "https://api.telegram.org/", json_response(200, {"ok": True}))
    write_json(
        tmp_path / "roster.json",
        Roster(
            admins=[
                RosterEntry(user_id="u1", chat_id="111"),
                RosterEntry(user_id="u2", chat_id="222"),
            ]
        ),
    )
    notifier = _notifier(tmp_path, http, _client(http))
    assert notifier.send(_notice("failed_down")) == "telegram"
    telegram = [r for r in http.requests if "telegram" in r["url"]]
    assert [r["body"]["chat_id"] for r in telegram] == ["111", "222"]
    queued = list((tmp_path / "outbox").glob("*.json"))
    assert len(queued) == 1 and '"telegram_sent": true' in queued[0].read_text(encoding="utf-8")
    # The app comes back: the queued notice goes to it for push.
    http.on("POST", f"{BASE}/api/deploy/notice", json_response(200, {}))
    assert notifier.flush_outbox() == 1
    assert not list((tmp_path / "outbox").glob("*.json"))


def test_bot_token_never_lands_in_files(tmp_path: Path) -> None:
    """REQ-OPS-CD-16: no secret in the deploy home."""
    http = FakeHttp()
    http.on("POST", f"{BASE}/", HttpUnavailable("refused"))
    http.on("POST", "https://api.telegram.org/", HttpUnavailable("dns"))
    write_json(tmp_path / "roster.json", Roster(admins=[RosterEntry(user_id="u1", chat_id="111")]))
    _notifier(tmp_path, http, _client(http)).send(_notice())
    for path in tmp_path.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            assert "bot-secret" not in text and "deploy-token" not in text


def test_due_throttles_repeats(tmp_path: Path) -> None:
    """REQ-OPS-CD-8: one deferral notice per blocker every 6 hours."""
    now = [T0]
    notifier = Notifier(
        home=tmp_path, app=_client(FakeHttp()), http=FakeHttp(), env=dict, now=lambda: now[0]
    )
    assert notifier.due("k", timedelta(hours=6))
    assert not notifier.due("k", timedelta(hours=6))
    now[0] = T0 + timedelta(hours=6)
    assert notifier.due("k", timedelta(hours=6))


def test_done_notice_lists_paused_and_resumed() -> None:
    """REQ-OPS-CD-58."""
    report = ResumeReport(
        drain_id="d1",
        complete=True,
        items=[
            ResumeItem(
                kind="backfill",
                label="backfill (unit DU:2026-11-30)",
                paused_as="parked",
                outcome="resumed",
            ),
            ResumeItem(
                kind="ingest",
                label="ingest of 1,240 tickers",
                paused_as="parked",
                outcome="not_resumed",
                reason="field 'source' is not valid",
            ),
        ],
    )
    text = notice_text("done", None, resume=report)
    assert "Paused for the update: backfill (unit DU:2026-11-30), ingest of 1,240 tickers." in text
    assert "Did not resume: ingest of 1,240 tickers (field 'source' is not valid)." in text
    assert resume_lines(None) == ""


# ---- the gate over a scripted launcher and app ---------------------------------------


class ScriptedApp:
    def __init__(
        self, clock: FakeClock, healthy_from: float, sha: str, migrations: Migrations
    ) -> None:
        self.clock = clock
        self.healthy_from = T0 + timedelta(seconds=healthy_from)
        self.sha = sha
        self.migrations = migrations
        self.down_at = None

    def health(self) -> bool:
        now = self.clock.now()
        if self.down_at is not None and now >= self.down_at:
            return False
        return now >= self.healthy_from

    def readiness(self):
        from stonks.autodeploy.contract import Readiness

        return Readiness(sha=self.sha, migrations=self.migrations)


def _gate(clock: FakeClock, app, launcher_status) -> HealthGate:
    return HealthGate(
        app=app,
        clock=clock,
        launcher=launcher_status,
        db_init_timeout_s=600,
        health_timeout_s=60,
        stable_s=120,
    )  # type: ignore[arg-type]


def _release(sha: str = "n" * 40, migrations: Migrations | None = None) -> ReleasePointer:
    return ReleasePointer(
        sha=sha, path="x", migrations=migrations or Migrations(state=["001"], lake=["001"])
    )


def _serving(sha: str, count: int = 2) -> LauncherStatus:
    return LauncherStatus(phase="serving", sha=sha, start_count=count, at=T0)


def test_gate_passes_after_two_healthy_minutes() -> None:
    """REQ-OPS-CD-20."""
    clock = FakeClock()
    release = _release()
    app = ScriptedApp(clock, 20, release.sha, release.migrations)
    result = _gate(clock, app, lambda: _serving(release.sha)).run(
        release, release, baseline_starts=1
    )
    assert result.ok and not result.migrations_applied
    assert clock.slept >= 120


def test_gate_fails_without_health_within_60_s() -> None:
    """REQ-OPS-CD-20, P49: serve within 60 s."""
    clock = FakeClock()
    release = _release()
    app = ScriptedApp(clock, 90, release.sha, release.migrations)
    result = _gate(clock, app, lambda: _serving(release.sha)).run(release, None, baseline_starts=1)
    assert not result.ok and "within 60 s" in (result.reason or "")


def test_gate_fails_on_a_missing_migration_and_flags_it() -> None:
    """REQ-OPS-CD-20, CD-22."""
    clock = FakeClock()
    release = _release(migrations=Migrations(state=["001", "068_drain"], lake=["001"]))
    previous = _release("p" * 40)
    app = ScriptedApp(clock, 5, release.sha, Migrations(state=["001"], lake=["001"]))
    result = _gate(clock, app, lambda: _serving(release.sha)).run(
        release, previous, baseline_starts=1
    )
    assert not result.ok and "state:68" in (result.reason or "")
    assert result.migrations_applied


def test_gate_fails_when_the_launcher_restarts_the_app() -> None:
    """REQ-OPS-CD-20: a crash after the start is a failure."""
    clock = FakeClock()
    release = _release()
    app = ScriptedApp(clock, 5, release.sha, release.migrations)
    status = {"v": _serving(release.sha, 2)}

    def bump() -> None:
        if clock.now() >= T0 + timedelta(seconds=60):
            status["v"] = _serving(release.sha, 3)

    clock.hooks.append(bump)
    result = _gate(clock, app, lambda: status["v"]).run(release, release, baseline_starts=1)
    assert not result.ok and "crashed" in (result.reason or "")


def test_gate_times_out_when_the_release_never_starts() -> None:
    """REQ-OPS-CD-20: db init has its own 10 minute limit."""
    clock = FakeClock()
    release = _release()
    app = ScriptedApp(clock, 0, release.sha, release.migrations)
    old = LauncherStatus(phase="waiting_hold", sha="o" * 40, start_count=1, at=T0)
    result = _gate(clock, app, lambda: old).run(release, release, baseline_starts=1)
    assert not result.ok and "did not start serving within 600 s" in (result.reason or "")
