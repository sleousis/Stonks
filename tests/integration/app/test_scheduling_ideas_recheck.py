"""REQ-LEAD-IDEA-3: the weekly ``ideas_recheck`` scheduler action on the
``api``, ``in_process`` and ``local`` backends, each against real stores.
No built-in idea ships a stored result yet, so each backend reports that it
had nothing to check, and the route of the newest checks answers."""

from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient

from stonks.scheduling.api_backend import API_ACTIONS
from stonks.scheduling.config import default_jobs
from stonks.scheduling.in_process import IN_PROCESS_ACTIONS, InProcessExecutor
from stonks.scheduling.local import LOCAL_ACTIONS, LocalExecutor
from tests.integration.app.test_scheduling_backends import _ctx, api_executor  # noqa: F401

FIRE = date(2026, 3, 22)


def test_every_backend_registers_the_weekly_action():
    for actions in (API_ACTIONS, IN_PROCESS_ACTIONS, LOCAL_ACTIONS):
        assert "ideas_recheck" in actions.names()
    job = next(j for j in default_jobs() if j.action == "ideas_recheck")
    assert job.trigger.type == "daily"
    assert job.trigger.weekdays == [6]


def _skipped(out) -> None:
    assert out.status == "skipped", out.detail
    assert out.detail["reason"] == "no_stored_results"
    assert out.detail["checked"] == []


def test_api_backend_checks_through_the_api(settings, seeded, api_executor):  # noqa: F811
    ctx, _ = _ctx(settings, api_executor, "ideas_recheck", FIRE)
    _skipped(api_executor.execute(ctx))


def test_in_process_backend_checks_on_the_job_runner(settings, seeded, services):
    ex = InProcessExecutor(services)
    _skipped(ex.execute(_ctx(settings, ex, "ideas_recheck", FIRE)[0]))


def test_local_backend_checks_in_this_process(settings, seeded):
    ex = LocalExecutor()
    _skipped(ex.execute(_ctx(settings, ex, "ideas_recheck", FIRE)[0]))


def test_the_newest_checks_route_lists_each_idea_once(client: TestClient, settings):
    from datetime import UTC, datetime

    from stonks.ideas.recheck import IdeaCheck, record_check
    from stonks.store.state import SqliteState

    state = SqliteState(settings.state.path)
    try:
        record_check(
            state,
            IdeaCheck(
                idea_id="hold_the_market",
                checked_at=datetime(2026, 12, 20, tzinfo=UTC),
                state="held_up",
                tolerance=0.05,
                moved=True,
                changes=["Walk-forward test now fails."],
            ),
        )
    finally:
        state.close()
    response = client.get("/api/ideas/checks")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [c["idea_id"] for c in body] == ["hold_the_market"]
    assert body[0]["changes"] == ["Walk-forward test now fails."]
    assert body[0]["checked_at"].startswith("2026-12-20")
