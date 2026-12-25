"""API hardening: the safety ceiling, body caps, Idempotency-Key replay,
the upstream deadline, job retention and the shared token's deprecation
(REQ-ACCT-SEC-7, REQ-API-OPS-3, REQ-API-WRITE-2, REQ-API-ERR-12,
REQ-API-JOBS-13, REQ-ACCT-TOK-10)."""

from __future__ import annotations

import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from stonks.app.housekeeping import run_api_housekeeping
from stonks.app.jobs import JobStore
from stonks.app.upstream import UpstreamSession, UpstreamUnavailable, call_upstream
from stonks.store.state import SqliteState
from tests.integration.app.conftest import AUTH, REMOTE


@pytest.fixture
def api(app):
    with TestClient(app, client=REMOTE) as c:
        yield c


# ---- the safety ceiling (REQ-ACCT-SEC-7, REQ-QUAL-SEC-10, REQ-API-WRITE-9) -------------


def test_one_credential_over_the_ceiling_gets_429_with_retry_after(api, settings):
    settings.api.rate_ceiling_per_minute = 3
    for _ in range(3):
        assert api.get("/api/strategies", headers=AUTH).status_code == 200
    over = api.get("/api/strategies", headers=AUTH)
    assert over.status_code == 429
    assert over.json()["code"] == "rate_limited"
    assert 1 <= int(over.headers["Retry-After"]) <= 60
    # Health needs no credential and is never counted.
    assert api.get("/api/health").status_code == 200


def test_writes_count_too_and_zero_turns_the_ceiling_off(api, settings):
    settings.api.rate_ceiling_per_minute = 2
    assert api.post("/api/portfolios", json={"name": "a"}, headers=AUTH).status_code < 429
    assert api.get("/api/strategies", headers=AUTH).status_code == 200
    assert api.post("/api/portfolios", json={"name": "b"}, headers=AUTH).status_code == 429
    settings.api.rate_ceiling_per_minute = 0
    assert api.get("/api/strategies", headers=AUTH).status_code == 200


def test_the_ceiling_is_per_credential(app, settings):
    from stonks.api.limits import RateCeiling, RateLimited

    clock = [0.0]
    ceiling = RateCeiling(clock=lambda: clock[0])
    ceiling.hit("token:a", 2)
    ceiling.hit("token:a", 2)
    with pytest.raises(RateLimited):
        ceiling.hit("token:a", 2)
    ceiling.hit("token:b", 2)  # another credential is not slowed
    clock[0] = 60.0  # a minute later the window has moved on
    ceiling.hit("token:a", 2)


# ---- body caps (REQ-API-OPS-3) ------------------------------------------------------------


def test_a_body_over_the_cap_is_413_too_large(api, settings):
    settings.api.max_body_bytes = 2048
    big = {"name": "x" * 4096}
    r = api.post("/api/portfolios", json=big, headers=AUTH)
    assert r.status_code == 413
    assert r.json()["code"] == "too_large"


def test_a_streamed_body_over_the_cap_is_413(api, settings):
    settings.api.max_body_bytes = 2048

    def chunks():
        for _ in range(8):
            yield b"x" * 1024

    r = api.post(
        "/api/portfolios",
        content=chunks(),
        headers={**AUTH, "Content-Type": "application/json"},
    )
    assert r.status_code == 413
    assert r.json()["code"] == "too_large"


def test_uploads_may_be_larger_than_other_bodies(api, settings):
    settings.api.max_body_bytes = 2048
    settings.api.max_upload_bytes = 64 * 1024
    files = {"file": ("s.csv", b"a,b\n" * 4000, "text/csv")}
    r = api.post("/api/imports/preview", files=files, headers=AUTH)
    assert r.status_code != 413
    settings.api.max_upload_bytes = 4096
    r = api.post("/api/imports/preview", files=files, headers=AUTH)
    assert r.status_code == 413


# ---- Idempotency-Key (REQ-API-WRITE-2) ------------------------------------------------------


def _portfolios(api) -> list[dict]:
    return api.get("/api/portfolios", headers=AUTH).json()["items"]


def test_a_repeated_key_returns_the_first_answer_and_acts_once(api):
    before = len(_portfolios(api))
    headers = {**AUTH, "Idempotency-Key": "make-book-1"}
    first = api.post("/api/portfolios", json={"name": "Once"}, headers=headers)
    assert first.status_code == 201, first.text
    again = api.post("/api/portfolios", json={"name": "Once"}, headers=headers)
    assert again.status_code == 201
    assert again.json() == first.json()
    assert again.headers["Idempotent-Replayed"] == "true"
    assert len(_portfolios(api)) == before + 1


def test_the_same_key_with_another_body_is_refused(api):
    headers = {**AUTH, "Idempotency-Key": "make-book-2"}
    assert api.post("/api/portfolios", json={"name": "A"}, headers=headers).status_code == 201
    other = api.post("/api/portfolios", json={"name": "B"}, headers=headers)
    assert other.status_code == 422
    assert other.json()["code"] == "idempotency_key_reused"


def test_scripts_may_leave_the_key_out(api):
    assert api.post("/api/portfolios", json={"name": "C"}, headers=AUTH).status_code == 201


def test_a_bad_key_is_400(api):
    headers = {**AUTH, "Idempotency-Key": "x" * 300}
    r = api.post("/api/portfolios", json={"name": "D"}, headers=headers)
    assert r.status_code == 400


def test_a_kept_answer_never_reaches_a_bad_credential(api):
    headers = {**AUTH, "Idempotency-Key": "make-book-3"}
    assert api.post("/api/portfolios", json={"name": "E"}, headers=headers).status_code == 201
    stranger = {"Authorization": "Bearer wrong", "Idempotency-Key": "make-book-3"}
    r = api.post("/api/portfolios", json={"name": "E"}, headers=stranger)
    assert r.status_code == 401


# ---- the shared token is deprecated (REQ-ACCT-TOK-10) ---------------------------------------


def test_answers_to_the_shared_token_say_it_is_deprecated(api):
    r = api.get("/api/strategies", headers=AUTH)
    assert r.headers["Deprecation"] == "true"
    assert "next release" in r.headers["X-Stonks-Warning"]


def test_failed_bearer_tokens_get_429_and_a_good_one_still_works(api):
    """REQ-API-AUTH-19."""
    for _ in range(5):
        r = api.get("/api/strategies", headers={"Authorization": "Bearer wrong"})
        assert r.status_code == 401
    over = api.get("/api/strategies", headers={"Authorization": "Bearer wrong"})
    assert over.status_code == 429
    assert int(over.headers["Retry-After"]) >= 1
    assert api.get("/api/strategies", headers=AUTH).status_code == 200


def test_a_held_state_lock_at_sign_in_is_503_busy_with_retry_after(api, app, settings, monkeypatch):
    """REQ-ACCT-OPS-5."""
    monkeypatch.setattr("stonks.store.state.BUSY_TIMEOUT_SECONDS", 0.2)
    holder = sqlite3.connect(str(settings.state.path), isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        r = api.post("/api/auth/login", json={"email": "a@example.com", "password": "x" * 14})
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert r.status_code == 503
    assert r.json()["code"] == "busy"
    assert int(r.headers["Retry-After"]) >= 1


# ---- the upstream deadline (REQ-API-ERR-12) ---------------------------------------------------


def test_a_slow_upstream_call_is_cut_off_with_503_naming_the_provider():
    started = time.monotonic()
    with pytest.raises(UpstreamUnavailable) as caught:
        call_upstream("IBKR", lambda: time.sleep(2), timeout=0.1)
    assert time.monotonic() - started < 1.5
    assert caught.value.http_status == 503
    assert caught.value.code == "upstream_unavailable"
    assert caught.value.problem_extensions() == {"provider": "IBKR"}
    assert "IBKR" in str(caught.value)


def test_an_unreachable_upstream_is_503_and_other_errors_pass_through():
    def refused() -> None:
        raise ConnectionRefusedError("nope")

    with pytest.raises(UpstreamUnavailable):
        call_upstream("EODHD", refused, timeout=1)

    def broken() -> None:
        raise ValueError("bad input")

    with pytest.raises(ValueError):
        call_upstream("EODHD", broken, timeout=1)
    assert call_upstream("EODHD", lambda: 7, timeout=1) == 7


def test_an_upstream_session_makes_every_call_on_one_thread():
    """A broker may keep a SQLite connection, which only works on the thread
    that made it. The clean-up runs there too, after a late call, unwaited."""
    order: list[str] = []
    release, cleaned = threading.Event(), threading.Event()

    def late() -> None:
        release.wait(5)
        order.append("late call")

    def clean() -> None:
        order.append("clean-up")
        cleaned.set()

    with UpstreamSession("IBKR", timeout=0.2) as session:
        threads = {session(threading.get_ident) for _ in range(3)}
        assert len(threads) == 1 and threading.get_ident() not in threads
        with pytest.raises(UpstreamUnavailable, match="IBKR"):
            session(late)
        session.later(lambda: 1 / 0)  # a failed clean-up never stops the next one
        session.later(clean)
        assert order == []
    release.set()
    assert cleaned.wait(5)
    assert order == ["late call", "clean-up"]


# ---- job retention (REQ-API-JOBS-13) ------------------------------------------------------------


def _age(path, job_id: str, days: int) -> None:
    then = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="microseconds")
    with SqliteState(path) as state:
        state.execute(
            "UPDATE jobs SET status = 'succeeded', created_at = ?, finished_at = ? WHERE id = ?",
            [then, then, job_id],
        )


def test_finished_jobs_older_than_30_days_are_pruned_and_answer_job_expired(api, settings):
    store = JobStore(settings.state.path)
    # Not a lab kind: finished lab jobs are kept 180 days (REQ-LAB-PERF-6).
    old = store.create("ingest", {})
    recent = store.create("ingest", {})
    waiting = store.create("ingest", {})
    _age(settings.state.path, old.id, 31)
    _age(settings.state.path, recent.id, 5)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE jobs SET created_at = ? WHERE id = ?",
            [(datetime.now(UTC) - timedelta(days=90)).isoformat(), waiting.id],
        )

    counts = run_api_housekeeping(settings)

    assert counts["jobs_pruned"] == 1
    gone = api.get(f"/api/jobs/{old.id}", headers=AUTH)
    assert gone.status_code == 404
    assert gone.json()["code"] == "job_expired"
    assert api.get(f"/api/jobs/{recent.id}", headers=AUTH).status_code == 200
    assert api.get(f"/api/jobs/{waiting.id}", headers=AUTH).status_code == 200
    never = api.get("/api/jobs/job_unknown", headers=AUTH)
    assert never.status_code == 404 and never.json()["code"] == "not_found"


def test_housekeeping_prunes_old_idempotency_answers(api, settings):
    headers = {**AUTH, "Idempotency-Key": "old-key"}
    assert api.post("/api/portfolios", json={"name": "Old"}, headers=headers).status_code == 201
    later = datetime.now(UTC) + timedelta(hours=25)
    counts = run_api_housekeeping(settings, clock=lambda: later)
    assert counts["idempotency_keys_pruned"] == 1


# ---- token expiry notice (REQ-ACCT-TOK-8) ----------------------------------------------------


def test_the_owner_is_told_once_seven_days_before_a_token_expires(settings, seeded):
    from stonks.accounts import DEFAULT_OWNER_ID

    now = datetime.now(UTC)
    with SqliteState(settings.state.path) as state:
        for tid, days in (("tsoon", 5), ("tlater", 40)):
            state.execute(
                "INSERT INTO api_tokens (id, user_id, name, token_hash, scopes, created_at,"
                " expires_at) VALUES (?, ?, ?, ?, '[\"read\"]', ?, ?)",
                [
                    tid,
                    DEFAULT_OWNER_ID,
                    f"mcp {tid}",
                    f"hash-{tid}",
                    now.isoformat(timespec="seconds"),
                    (now + timedelta(days=days)).isoformat(timespec="seconds"),
                ],
            )
    assert run_api_housekeeping(settings)["token_expiry_notices"] == 1
    assert run_api_housekeeping(settings)["token_expiry_notices"] == 0
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT title, message FROM alerts WHERE title LIKE '%API token%'")
        noticed = state.sql("SELECT id FROM api_tokens WHERE expiry_notice_at IS NOT NULL")
    assert len(rows) == 1 and "mcp tsoon" in rows[0]["message"]
    assert [r["id"] for r in noticed] == ["tsoon"]


def test_tokens_made_without_an_expiry_get_one_on_upgrade(tmp_path):
    from stonks.store.state import MIGRATIONS_DIR

    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
        state.execute(
            "INSERT INTO users (id, display_name, role, kind, status, created_at, email)"
            " VALUES ('u1', 'u', 'trader', 'human', 'active', '2026-01-01T00:00:00+00:00', 'u@x')"
        )
        state.execute(
            "INSERT INTO api_tokens (id, user_id, name, token_hash, scopes, created_at)"
            " VALUES ('t1', 'u1', 'old', 'h', '[]', '2026-03-01T10:00:00+00:00')"
        )
        state.execute("UPDATE api_tokens SET expires_at = NULL")
        script = next(MIGRATIONS_DIR.glob("*_api_hardening.sql")).read_text(encoding="utf-8")
        update = script[script.index("UPDATE api_tokens") :]
        state.con.executescript(update)
        row = state.sql("SELECT expires_at FROM api_tokens WHERE id = 't1'")[0]
    assert row["expires_at"] == "2027-03-01T10:00:00+00:00"


def test_the_ceiling_can_be_set_from_the_environment(monkeypatch, tmp_path):
    from stonks.config import load_settings

    monkeypatch.setenv("STONKS_API_RATE_CEILING_PER_MINUTE", "0")
    assert load_settings().api.rate_ceiling_per_minute == 0
