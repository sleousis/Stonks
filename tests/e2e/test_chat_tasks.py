"""A person's repeated questions (CHAT-TASK) on desktop and on a phone: save
one from an example, move it to an exchange's close, run it now, find the
answer, pause all and delete it. The page passes axe, never scrolls sideways
and gives every control 44px on a phone, in English and in Greek."""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import expect

from stonks.assistant.task_store import TaskStore
from stonks.store.state import SqliteState
from tests.e2e.achat import answers, person, script, tracked
from tests.e2e.conftest import serve_stack
from tests.e2e.phone_rules import phone_problems

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    yield from serve_stack(tmp_path_factory, "chat-tasks")


@pytest.fixture
def browse(browse):
    yield from tracked(browse)


def test_a_task_is_made_changed_run_paused_and_deleted(browse, stack, viewport):
    someone = person(stack, viewport, "tasks")
    v = browse(someone)
    page = v.go("/assistant/tasks")
    expect(page.get_by_role("heading", level=1)).to_have_text("Assistant tasks")
    expect(page.get_by_text("No tasks yet")).to_be_visible()
    v.check_page("tasks-empty")

    page.get_by_role("button", name="Is there news on the companies I hold").click()
    mark = script(stack, viewport, "tasks", [{"text": "Nothing to read today."}])
    page.get_by_label("What to ask").fill(f"Any news on my companies? {mark}")
    page.get_by_role("button", name="Save task").click()
    task = page.locator(".task")
    expect(task).to_have_count(1)
    expect(task).to_contain_text("Monday to Friday at 08:00")

    task.get_by_role("button", name="Change").click()
    page.get_by_role("radio", name="Around market hours").click()
    page.get_by_label("Exchange").select_option(label="Athens")
    page.get_by_label("Minutes").fill("15")
    page.get_by_role("button", name="Save task").click()
    expect(task).to_contain_text("15 min after Athens closes")

    task.get_by_role("button", name="Run now").click()
    expect(page).to_have_url(re.compile(r"/assistant/cnv_"))
    expect(answers(page).last).to_contain_text("Nothing to read today.", timeout=30_000)

    store = TaskStore(lambda: SqliteState(stack.data_dir / "state.sqlite"))
    [row] = store.tasks(someone.user_id)
    deadline = time.monotonic() + 20
    while store.runs(someone.user_id, row.id, 1)[0].status == "running":
        assert time.monotonic() < deadline, "the run did not end"
        page.wait_for_timeout(250)
    page = v.go("/assistant/tasks")
    last = task.locator(".last a")
    expect(last).to_be_visible(timeout=20_000)
    expect(last).to_have_attribute("href", re.compile(r"/assistant/cnv_"))

    # a run that was missed says why
    assert row.next_run_at is not None
    now = datetime.now(UTC)
    store.claim(row, next_run_at=row.next_run_at + timedelta(days=1), now=now, missed="app_off")
    page.reload()
    expect(task).to_contain_text("Stonks was off at that time.")
    task.get_by_role("button", name="History").click()
    expect(task.locator(".runs li")).to_have_count(2)
    v.check_page("tasks")
    if v.phone:
        assert "\n".join(phone_problems(page)) == ""

    pause = page.get_by_role("switch", name="Pause all")
    pause.click()
    expect(page.get_by_text("All your tasks and briefings are paused.")).to_be_visible()
    pause.click()
    expect(page.get_by_text("All your tasks and briefings are paused.")).to_have_count(0)

    assert v.api("PUT", "/api/auth/me/language", data={"language": "el"}).ok
    page.evaluate("localStorage.setItem('stonks.language', 'el')")
    page.reload()
    expect(page.get_by_role("heading", level=1)).to_have_text("Προγραμματισμένες ερωτήσεις")
    expect(task).to_have_count(1)
    v.check_page("tasks-el")
    if v.phone:
        assert "\n".join(phone_problems(page)) == ""

    task.get_by_role("button", name="Διαγραφή").click()
    task.locator(".confirm .btn-danger").click()
    expect(page.locator(".task")).to_have_count(0)
