"""The release check of ``tools/api_load.py`` (REQ-API-OPS-6, owner decision
API13): Today reads p95 under 300 ms, health under 50 ms, a job start under
500 ms. It warns and never blocks a release."""

from __future__ import annotations

import time

from tools import api_load, load_target


def _fetch(slow: dict[str, float]):
    """Sleeps ``slow[path]``; ``slow["today"]`` for every read but health."""

    def fetch(path: str) -> None:
        today = slow.get("today", 0.0) if path != "/api/health" else 0.0
        time.sleep(slow.get(path, today))

    return fetch


def _check(slow: dict[str, float], job_seconds: float | None = 0.0, **kw):
    def start_job() -> None:
        time.sleep(job_seconds or 0.0)

    return api_load.release_check(
        "http://unused",
        seconds=0.2,
        clients=2,
        fetch=_fetch(slow),
        start_job=None if job_seconds is None else start_job,
        **kw,
    )


def test_the_budgets_are_the_owners_numbers():
    assert api_load.TODAY_P95_MS == 300.0
    assert api_load.HEALTH_P95_MS == 50.0
    assert api_load.JOB_START_MS == 500.0
    # one list of Today reads, shared with the load target
    assert load_target.TODAY_PATHS is api_load.TODAY_PATHS


def test_fast_reads_pass_with_no_warning():
    check = _check({})
    assert check.warnings == []
    assert check.today_p95_ms < 300 and check.health_p95_ms < 50
    assert check.job_start_ms is not None and check.job_start_ms < 500


def test_each_budget_over_its_number_warns_and_names_it():
    check = _check({"/api/health": 0.08, "today": 0.35}, job_seconds=0.55)
    text = " ".join(check.warnings)
    assert len(check.warnings) == 3
    assert "Today reads" in text and "300 ms" in text
    assert f"slowest: {check.slowest_today_path}" in text  # the slow page is named
    assert "health" in text and "50 ms" in text
    assert "job start" in text and "500 ms" in text


def test_the_job_start_can_be_left_out():
    check = _check({}, job_seconds=None)
    assert check.job_start_ms is None and check.warnings == []


def test_failed_reads_warn_too():
    def fetch(path: str) -> None:
        raise OSError("refused")

    check = api_load.release_check(
        "http://unused", seconds=0.1, clients=1, fetch=fetch, start_job=None
    )
    assert any("failed" in w for w in check.warnings)


def test_the_release_check_never_blocks(monkeypatch, capsys):
    slow = api_load.ReleaseCheck(
        today_p95_ms=900.0,
        health_p95_ms=200.0,
        job_start_ms=2000.0,
        slowest_today_path="/api/pnl",
        warnings=["Today reads p95 900 ms is over 300 ms"],
    )
    monkeypatch.setattr(api_load, "release_check", lambda *a, **k: slow)
    assert api_load.main(["--release-check", "--url", "http://unused"]) == 0
    out = capsys.readouterr().out
    assert "warning: Today reads p95 900 ms is over 300 ms" in out
