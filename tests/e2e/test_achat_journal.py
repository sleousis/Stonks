"""Save to journal (CHAT-MSG-10): an answer goes to the journal as a note
on a ticker, and the journal's Notes view shows it with the way back to the
chat. Desktop and a 390 x 844 phone."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.e2e.achat import answers, open_chat, person, script, send, tracked, wait_idle

pytestmark = pytest.mark.e2e


@pytest.fixture
def browse(browse):
    yield from tracked(browse)


def test_an_answer_saved_to_the_journal_shows_under_notes(browse, stack, viewport):
    mark = script(stack, viewport, "jn1", [{"text": "AAPL.US closed at 190 on the day."}])
    visit = browse(person(stack, viewport, "jn1"))
    page = open_chat(visit)
    send(page, f"how did apple close {mark}")
    wait_idle(page)
    answer = answers(page).last
    expect(answer).to_contain_text("AAPL.US closed at 190")
    answer.get_by_role("button", name="More", exact=True).click()
    answer.get_by_role("button", name="Save to journal").click()
    form = answer.locator("app-save-to-journal")
    expect(form.get_by_role("textbox", name="Ticker")).to_have_value("AAPL.US")
    form.get_by_role("button", name="Save", exact=True).click()
    expect(form).to_contain_text("Saved to your journal under AAPL.US.")
    form.get_by_role("link", name="Open notes").click()
    expect(page).to_have_url(f"{stack.base_url}/journal?tab=notes")
    note = page.locator(".jn-list > li").first
    expect(note).to_contain_text("AAPL.US closed at 190")
    expect(note.get_by_role("link", name="Open the chat")).to_be_visible()
    width = page.evaluate("document.documentElement.scrollWidth")
    assert width <= page.viewport_size["width"], "the Notes view scrolls sideways"
