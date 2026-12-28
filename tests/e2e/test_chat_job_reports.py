"""An open chat shows how a job it started ended, without a question and
without a reload (CHAT-FAIL-36). The server finds the ended job by itself."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from stonks.app.jobs import JobStore
from stonks.assistant.chat_store import ChatStore
from stonks.store.state import SqliteState
from tests.e2e.achat import answers, open_chat, person, script, send, tracked, wait_idle
from tests.e2e.conftest import serve_stack

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    yield from serve_stack(tmp_path_factory, "chat-job-reports")


@pytest.fixture
def browse(browse):
    yield from tracked(browse)


def end_a_job(stack, owner: str, chat: str, kind: str, status: str, **end) -> str:
    """A job the chat's only tool call started, which has just ended."""
    path = stack.data_dir / "state.sqlite"
    jobs, store = JobStore(path), ChatStore(lambda: SqliteState(path))
    call = next(m.tool_call_id for m in store.all_messages(chat) if m.role == "tool")
    ref = {"class_path": "stonks.strategies.examples.momentum:Momentum"}
    job = jobs.create(kind, {"strategy": ref}, owner_id=owner, executor="worker")
    store.record_created(
        user_id=owner, conversation_id=chat, tool_call_id=call, kind="job", object_id=job.id
    )
    jobs.finish(job.id, status, **end)
    return job.id


def test_the_chat_shows_its_ended_job_live_and_after_a_reload(browse, stack, viewport):
    someone = person(stack, viewport, "job-report")
    visit = browse(someone)
    mark = script(
        stack, viewport, "job-report", [{"tools": [{"name": "list_portfolios"}]}, {"text": "Done."}]
    )
    page = open_chat(visit)
    send(page, f"Test momentum for me {mark}")
    wait_idle(page)
    chat = page.url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]

    job_id = end_a_job(
        stack, someone.user_id, chat, "lab_run", "succeeded", result={"verdict": "fail"}
    )
    report = answers(page).last.locator("[data-job-report]")
    expect(report).to_have_count(1, timeout=20_000)
    expect(report).to_contain_text("Lab run, Momentum")
    expect(report).to_contain_text("The strategy did not survive the robustness tests.")
    expect(report.get_by_role("link", name="Open the result")).to_have_attribute(
        "href", f"/lab?job={job_id}"
    )

    page.reload()
    report = answers(page).last.locator("[data-job-report]")
    expect(report).to_have_count(1, timeout=20_000)

    end_a_job(
        stack, someone.user_id, chat, "ingest", "failed", error="The data source did not answer."
    )
    expect(report).to_have_count(2, timeout=20_000)
    expect(report.last).to_contain_text("The data source did not answer.")
