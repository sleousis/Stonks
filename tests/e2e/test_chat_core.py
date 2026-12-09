"""The chat view, end to end: send, stream, stop, queue, Escape, edit and
versions, on desktop and on a phone. The stack serves the assistant from
:mod:`tests.e2e.fake_assistant`; a ``[[scenario:NAME]]`` marker picks the
script (design section 13.2).

The journeys need the page to render ``stk-chat-view``. Until the shell
mounts it they skip with that reason, so this file never fails for the wrong
cause. The source checks at the top run without a browser.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import Visit
from tests.e2e.test_chat_shell import chat_person, open_assistant

WEB_SRC = Path(__file__).resolve().parents[2] / "web" / "src" / "app"


# ---- source checks (no browser) ---------------------------------------------


def test_no_angular_sanitizer_bypass_in_console() -> None:
    """CHAT-SAFE-13: model output always goes through DOMPurify and Angular's
    sanitizer; nothing in the console bypasses Angular's sanitizer."""
    hits = [
        str(p.relative_to(WEB_SRC))
        for p in WEB_SRC.rglob("*.ts")
        if "bypassSecurityTrust" in p.read_text(encoding="utf-8")
    ]
    assert hits == []


def test_markdown_renders_with_raw_html_off() -> None:
    """CHAT-SAFE-13: the marked renderer escapes raw HTML instead of passing it."""
    text = (WEB_SRC / "shared" / "markdown" / "marked-renderer.ts").read_text(encoding="utf-8")
    assert "escapeHtml" in text
    assert re.search(r"html\s*\(", text)


# ---- journeys ---------------------------------------------------------------


def chat_view(visit: Visit) -> Page:
    page = open_assistant(visit)
    if page.locator("stk-chat-view").count() == 0:
        pytest.skip("the shell does not mount stk-chat-view yet")
    return page


#: Two Escape keydowns in one page call. Esc Esc must land within 500 ms, and
#: two separate presses can take longer on a loaded CI runner.
_ESC_ESC = """el => {
  for (let i = 0; i < 2; i++) {
    el.dispatchEvent(new KeyboardEvent('keydown', {
      key: 'Escape', code: 'Escape', bubbles: true, cancelable: true,
    }));
  }
}"""


def esc_esc(field) -> None:
    """Esc Esc as one gesture on a focused field (spec 5.3)."""
    field.focus()
    field.evaluate(_ESC_ESC)


def composer(page: Page):
    return page.locator("stk-chat-view app-composer textarea")


def send(page: Page, text: str) -> None:
    """Enter sends with a keyboard; on a touch screen Enter is a new line, so tap Send."""
    box = composer(page)
    box.fill(text)
    if page.evaluate("matchMedia('(pointer: coarse)').matches"):
        page.locator("app-composer button.send").click()
    else:
        box.press("Enter")


@pytest.mark.e2e
def test_send_stream_and_stop(browse, stack, viewport):
    """CHAT-CONV-3, CHAT-QUEUE-4, CHAT-CONV-19: the message shows at once,
    Send becomes Stop while the answer streams, Stop keeps the partial answer
    with Stopped and Retry, and Send comes back."""
    visit = browse(chat_person(stack, viewport, "core-stop"))
    page = chat_view(visit)
    send(page, "Tell me a long story [[scenario:plain]]")
    expect(page.locator("app-user-message .bubble").last).to_contain_text("Tell me a long story")
    stop = page.locator("app-composer .send[data-mode='stop']")
    expect(stop).to_be_visible()
    page.wait_for_timeout(600)
    stop.click()
    expect(page.locator("app-ending-line")).to_contain_text("Stopped")
    expect(page.get_by_role("button", name="Retry")).to_be_visible()
    expect(page.locator("app-composer .send[data-mode='send']")).to_be_visible()
    assert page.locator("app-message-answer .text").last.inner_text().strip() != ""


@pytest.mark.e2e
def test_queue_and_escape(browse, stack, viewport):
    """CHAT-QUEUE-1, CHAT-QUEUE (spec 5.4): a message sent while streaming
    queues visibly; Up in the empty box takes it back, Escape stops."""
    visit = browse(chat_person(stack, viewport, "core-queue"))
    page = chat_view(visit)
    send(page, "First [[scenario:plain]]")
    expect(page.locator("app-composer .send[data-mode='stop']")).to_be_visible()
    send(page, "Second question")
    expect(page.get_by_role("region", name="Queued messages")).to_contain_text("Second question")
    composer(page).press("ArrowUp")
    expect(page.get_by_role("region", name="Queued messages")).to_have_count(0)
    expect(composer(page)).to_have_value(re.compile("Second question"))
    page.locator("stk-chat-view app-transcript").press("Escape")
    expect(page.locator("app-ending-line")).to_contain_text("Stopped")


@pytest.mark.e2e
def test_edit_makes_a_branch(browse, stack, viewport):
    """CHAT-QUEUE-6, CHAT-KEY (spec 5.8): Rewind's Restore conversation edits
    the last message, Send edit reruns it as a new version with 2/2 and the
    arrows go back to 1/2."""
    visit = browse(chat_person(stack, viewport, "core-edit"))
    page = chat_view(visit)
    send(page, "What is in my portfolio?")
    expect(page.locator("app-message-answer")).to_have_count(1, timeout=15_000)
    expect(page.locator("app-message-answer [aria-busy='true']")).to_have_count(0, timeout=15_000)
    expect(page.locator("app-composer .send[data-mode='send']")).to_be_visible(timeout=15_000)
    if visit.phone:
        # No arrow keys on a touch keyboard: tap the message to edit it.
        page.get_by_role("button", name="Edit message").last.click()
    else:
        esc_esc(composer(page))
        rewind = page.get_by_role("dialog", name="Go back to")
        rewind.get_by_role("button", name=re.compile("What is in my portfolio")).click()
        rewind.get_by_role("button", name="Restore conversation").click()
    box = page.get_by_label("Edit your message")
    box.fill("What is in my portfolio today?")
    page.get_by_role("button", name="Send edit").click()
    nav = page.get_by_role("group", name="Version 2 of 2")
    expect(nav).to_be_visible(timeout=15_000)
    nav.get_by_role("button", name="Previous version").click()
    expect(page.get_by_role("group", name="Version 1 of 2")).to_be_visible()


@pytest.mark.e2e
def test_streaming_layout_is_stable(browse, stack, viewport):
    """CHAT-STREAM-1: cumulative layout shift while an answer streams stays
    under 0.1 (text is written once per frame into a reserved column)."""
    visit = browse(chat_person(stack, viewport, "core-cls"))
    page = chat_view(visit)
    # Measure the stream only: let the page finish loading first (no buffered entries).
    expect(page.locator("app-composer textarea")).to_be_editable()
    page.wait_for_timeout(1_000)
    page.evaluate(
        """() => {
          window.__cls = 0;
          new PerformanceObserver((list) => {
            for (const e of list.getEntries()) if (!e.hadRecentInput) window.__cls += e.value;
          }).observe({ type: 'layout-shift', buffered: false });
        }"""
    )
    send(page, "Stream please [[scenario:plain]]")
    answer = page.locator("app-message-answer")
    expect(answer).to_have_count(1, timeout=20_000)
    expect(answer.locator("[aria-busy='true']")).to_have_count(0, timeout=30_000)
    expect(page.locator("app-composer .send[data-mode='send']")).to_be_visible(timeout=20_000)
    assert page.evaluate("window.__cls") < 0.1


@pytest.mark.e2e
def test_no_sideways_scroll_on_phone(browse, stack, viewport):
    """CHAT-PHONE-2: long answers, code and tables scroll inside their block."""
    if viewport != "phone":
        pytest.skip("phone only")
    visit = browse(chat_person(stack, viewport, "core-phone"))
    page = chat_view(visit)
    send(page, "Show everything [[scenario:kitchen_sink]]")
    expect(page.locator("app-composer .send[data-mode='send']")).to_be_visible(timeout=20_000)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


@pytest.mark.e2e
def test_follow_holds_through_a_full_turn_and_a_queued_one(browse, stack, viewport):
    """CHAT-STREAM-2: thinking, two tools, a widget, a streamed answer and a
    queued message that runs next: nobody scrolled, so the transcript ends at
    the bottom with no Jump to latest pill."""
    visit = browse(chat_person(stack, viewport, "core-follow"))
    page = chat_view(visit)
    send(page, "How is my book doing? [[scenario:full_turn]]")
    page.wait_for_timeout(9_000)
    send(page, "And what about cash?")
    expect(page.locator("app-user-message")).to_have_count(2, timeout=30_000)
    expect(page.locator("app-message-answer")).to_have_count(2, timeout=60_000)
    expect(page.locator("app-composer .send[data-mode='send']")).to_be_visible(timeout=60_000)
    page.wait_for_timeout(1_500)
    expect(page.locator("stk-chat-view .jump")).to_have_count(0)
    gap = page.evaluate(
        "() => { const s = document.querySelector('stk-chat-view .scroller');"
        " return s.scrollHeight - s.scrollTop - s.clientHeight; }"
    )
    assert gap <= 60, f"left {gap} px above the end"
