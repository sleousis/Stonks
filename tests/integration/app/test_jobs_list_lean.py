"""The job list leaves the stored results out.

A backtest's result holds its whole equity curve and trade list. The Jobs
page asks for the list every 2 seconds while anything runs, so a page of
forty would send megabytes nobody reads. ``GET /api/jobs/{id}`` has it."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.app import jobs as jobs_mod
from stonks.app.jobs import JobStore
from stonks.store.state import SqliteState
from tests.integration.app.conftest import AUTH, LOOPBACK

CURVE = [[f"2026-01-{d:02d}", 10_000.0 + d] for d in range(1, 29)] * 40


@pytest.fixture
def store(settings) -> JobStore:
    with SqliteState(settings.state.path) as s:
        s.migrate()
    return JobStore(settings.state.path)


def _finished(store: JobStore) -> str:
    job = store.create("lab_backtest", {"tickers": ["AAA.US"]})
    store.finish(job.id, "succeeded", result={"equity_curve": CURVE})
    return job.id


def test_a_list_never_reads_or_holds_a_result(store, monkeypatch):
    done = _finished(store)
    waiting = store.create("lab_backtest", {})
    parsed: list[str] = []
    real = jobs_mod.json.loads

    def loads(text, *args, **kwargs):
        parsed.append(text)
        return real(text, *args, **kwargs)

    monkeypatch.setattr(jobs_mod.json, "loads", loads)
    items = {j.id: j for j in store.list(limit=10).items}
    assert not any("equity_curve" in str(t) for t in parsed)
    assert items[done].result is None and items[done].has_result
    assert items[waiting.id].result is None and not items[waiting.id].has_result


def test_one_job_keeps_its_whole_result(store):
    job = store.get(_finished(store))
    assert job.result == {"equity_curve": CURVE} and job.has_result


def test_a_listed_job_is_the_same_as_the_job_but_for_its_result(store):
    """The list names its columns, so a column added later must be added
    there too: every other field reads the same from both."""
    job_id = _finished(store)
    left_out = {"result", "progress_tree", "server_time"}
    [listed] = store.list(limit=10).items
    assert listed.model_dump(exclude=left_out) == store.get(job_id).model_dump(exclude=left_out)


def test_the_list_names_every_column_but_the_heavy_ones(store, settings):
    with SqliteState(settings.state.path) as s:
        columns = {r["name"] for r in s.sql("PRAGMA table_info(jobs)")}
    assert set(jobs_mod.LIST_COLUMNS) == columns - {"result_json", "resume_json"}


def test_a_page_of_large_results_is_a_small_answer(settings, seeded, store):
    for _ in range(20):
        _finished(store)
    app = create_app(settings)
    with TestClient(app, client=LOOPBACK, headers=AUTH, base_url="http://127.0.0.1") as client:
        page = client.get("/api/jobs", params={"limit": 20})
        assert page.status_code == 200, page.text
        body = page.json()
        assert len(body["items"]) == 20
        assert all(j["result"] is None and j["has_result"] for j in body["items"])
        assert len(page.content) < 40_000
        one = client.get(f"/api/jobs/{body['items'][0]['id']}").json()
    assert one["result"] == {"equity_curve": CURVE}
