"""ACHAT-E2E-01 to 05 and 18 to 28: the full turn, interrupt and recovery
(docs/design/assistant-chat-e2e.md). Desktop and a 390 x 844 phone.
"""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import Request, Route, expect

from tests.e2e.achat import (
    DROPPABLE_STREAMS,
    answers,
    box,
    desktop_only,
    ending,
    open_chat,
    paragraphs,
    person,
    record_announcer,
    running,
    said,
    script,
    send,
    send_button,
    settle,
    status,
    stop,
    stop_controls,
    tool_rows,
    touch,
    tracked,
    wait_idle,
)

pytestmark = pytest.mark.e2e


@pytest.fixture
def browse(browse):
    """Every turn a scenario leaves running is stopped afterwards."""
    yield from tracked(browse)


THINK = [f"Weighing point {i + 1}. " for i in range(30)]


def test_e2e_01_enter_sends_and_shift_enter_adds_a_line(browse, stack, viewport):
    """ACHAT-E2E-01, CHAT-CONV-2, CHAT-PHONE-6."""
    mark = script(stack, viewport, "e01", [{"text": "Noted."}])
    visit = browse(person(stack, viewport, "e01"))
    page = open_chat(visit)
    field = box(page)
    if touch(page):
        field.tap()  # the composer reads a touch keyboard from the last pointer
        field.press_sequentially("line one")
        field.press("Enter")
        expect(field).to_have_value("line one\n")
        field.press_sequentially(f"line two {mark}")
        send_button(page).click()
    else:
        field.click()
        field.press_sequentially("line one")
        field.press("Shift+Enter")
        field.press_sequentially(f"line two {mark}")
        expect(field).to_have_value(f"line one\nline two {mark}")
        expect(page.locator("app-user-message")).to_have_count(0)
        field.press("Enter")
    bubble = page.locator("app-user-message .bubble").last
    expect(bubble).to_contain_text("line one")
    expect(bubble).to_contain_text("line two")
    expect(field).to_have_value("")
    wait_idle(page)
    expect(answers(page).last).to_contain_text("Noted.")
    if not visit.phone:
        expect(field).to_be_focused()


def test_e2e_02_waiting_for_the_first_word(browse, stack, viewport):
    """ACHAT-E2E-02, CHAT-STREAM-16, CHAT-STREAM-18."""
    mark = script(stack, viewport, "e02", [{"first_byte": 6, "text": "Here at last."}])
    page = open_chat(browse(person(stack, viewport, "e02")))
    send(page, f"Slow start {mark}")
    expect(status(page)).to_contain_text("Waiting for the model", timeout=4_000)
    expect(answers(page).last).not_to_contain_text("Here at last.")
    expect(page.get_by_text("Still waiting for the first word")).to_have_count(0)
    expect(answers(page).last).to_contain_text("Here at last.", timeout=15_000)
    wait_idle(page)
    expect(status(page)).to_have_count(0)


def test_e2e_03_live_thinking_folds_to_thought_for(browse, stack, viewport):
    """ACHAT-E2E-03, CHAT-THINK-15, CHAT-THINK-16."""
    mark = script(stack, viewport, "e03", [{"think": THINK, "pause": 0.1, "paragraphs": 2}])
    page = open_chat(browse(person(stack, viewport, "e03")))
    send(page, f"Think first {mark}")
    block = page.locator("app-thinking-block").first
    expect(block.locator("p.head")).to_contain_text(re.compile(r"^Thinking · \d"))
    expect(block.locator(".tail")).to_have_attribute("aria-hidden", "true")
    fold = block.get_by_role("button", name=re.compile(r"^Thought for \d"))
    expect(fold).to_be_visible(timeout=15_000)
    expect(fold).to_have_attribute("aria-expanded", "false")
    wait_idle(page)
    fold.focus()
    fold.press("Enter")
    expect(fold).to_have_attribute("aria-expanded", "true")
    expect(block.locator(".body")).to_contain_text("Weighing point 30.")


def test_e2e_04_streamed_answer_and_counters(browse, stack, viewport):
    """ACHAT-E2E-04, CHAT-STREAM-19, CHAT-A11Y-5."""
    mark = script(stack, viewport, "e04", [paragraphs(8)])
    page = open_chat(browse(person(stack, viewport, "e04")))
    send(page, f"Stream it {mark}")
    answer = answers(page).last
    expect(answer.locator("[aria-busy='true']")).to_have_count(1)
    expect(answer).to_contain_text("Paragraph 1")
    clock = status(page).locator(".fig").first
    expect(clock).to_have_text(re.compile(r"\d"))
    first = clock.inner_text()
    expect(clock).not_to_have_text(first, timeout=5_000)
    hint = status(page).locator(".hint")
    if touch(page):
        expect(hint).to_be_hidden()
    else:
        expect(hint).to_have_text("Esc to stop")
    expect(answer).to_contain_text("Paragraph 3")
    wait_idle(page)
    expect(answer.get_by_text(re.compile(r"^Answered in \d"))).to_be_visible()


def test_e2e_05_thinking_and_tools_in_order(browse, stack, viewport):
    """ACHAT-E2E-05, CHAT-THINK (segments in order), CHAT-TOOL (early start)."""
    page = open_chat(browse(person(stack, viewport, "e05")))
    send(page, "Read my book [[scenario:interleaved_thinking]]")
    wait_idle(page, timeout=40_000)
    order = answers(page).last.evaluate(
        """(a) => [...a.querySelectorAll('app-thinking-block, app-tool-row, .text')]
          .map((e) => e.matches('app-thinking-block') ? 'think'
                    : e.matches('app-tool-row') ? 'tool' : 'text')"""
    )
    collapsed = [k for i, k in enumerate(order) if i == 0 or order[i - 1] != k]
    assert collapsed[:4] == ["think", "tool", "think", "text"], order
    expect(tool_rows(page).first).to_contain_text("Read your portfolio")


# ---- interrupt and recovery ----------------------------------------------------------


def test_e2e_18_esc_stops(browse, stack, viewport):
    """ACHAT-E2E-18, CHAT-QUEUE-4, CHAT-STREAM-20, CHAT-TOOL-28, CHAT-A11Y-26."""
    mark = script(stack, viewport, "e18", [paragraphs(60)])
    page = open_chat(browse(person(stack, viewport, "e18")))
    record_announcer(page)
    send(page, f"Long story {mark}")
    expect(answers(page).last).to_contain_text("Paragraph 2")
    expect(stop_controls(page)).to_have_count(1)
    stop(page)
    expect(ending(page)).to_contain_text("Stopped · What should it do instead?")
    expect(send_button(page)).to_have_attribute("data-mode", "send")
    text = answers(page).last.inner_text()
    assert "Paragraph 1" in text
    assert "Paragraph 50" not in text, "Stop did not stop the stream"
    heard = said(page)
    assert any("Stopping" in s or "Answer stopped" in s for s in heard), heard
    if not touch(page):
        expect(box(page)).to_be_focused()


def test_e2e_19_esc_esc_rewind_and_edit_branch(browse, stack, viewport):
    """ACHAT-E2E-19, CHAT-KEY-12, CHAT-QUEUE-6."""
    desktop_only(viewport)
    mark = script(stack, viewport, "e19", [{"text": "First answer."}])
    page = open_chat(browse(person(stack, viewport, "e19")))
    send(page, f"Original question {mark}")
    wait_idle(page)
    field = box(page)
    field.focus()
    field.evaluate(
        """el => { for (let i = 0; i < 2; i++) el.dispatchEvent(new KeyboardEvent('keydown',
          { key: 'Escape', code: 'Escape', bubbles: true, cancelable: true })); }"""
    )
    sheet = page.get_by_role("dialog", name="Go back to")
    expect(sheet).to_be_visible()
    sheet.get_by_role("button", name=re.compile("Original question")).click()
    sheet.get_by_role("button", name="Restore conversation").click()
    editor = page.get_by_label("Edit your message")
    expect(editor).to_be_visible()
    editor.fill(f"Changed question {mark}")
    page.get_by_role("button", name="Send edit").click()
    group = page.get_by_role("group", name="Version 2 of 2")
    expect(group).to_be_visible(timeout=20_000)
    wait_idle(page)
    group.get_by_role("button", name="Previous version").click()
    expect(page.get_by_role("group", name="Version 1 of 2")).to_be_visible()
    expect(page.locator("app-user-message .bubble").last).to_contain_text("Original question")


def test_e2e_20_retry_after_a_failure(browse, stack, viewport):
    """ACHAT-E2E-20, CHAT-FAIL-1, CHAT-FAIL-15."""
    mark = script(
        stack,
        viewport,
        "e20",
        [{"error": "connection refused", "error_times": 1, "text": "Back on my feet."}],
    )
    page = open_chat(browse(person(stack, viewport, "e20")))
    send(page, f"Try me {mark}")
    expect(ending(page)).to_contain_text(re.compile(r"reach the model|not running", re.I))
    retry = page.get_by_role("button", name="Retry").last
    expect(retry).to_be_visible()
    retry.click()
    expect(answers(page).last).to_contain_text("Back on my feet.", timeout=20_000)


def test_e2e_21_cold_model_load(browse, stack, viewport):
    """ACHAT-E2E-21, CHAT-STREAM-24."""
    page = open_chat(browse(person(stack, viewport, "e21")))
    send(page, "Hello [[scenario:cold_load]]")
    # Counted from the send. On a server that just started, the first message
    # also waits for the tool list, before the model's 1.5 s cold check begins.
    expect(status(page)).to_contain_text("Loading e2e-keyword into memory", timeout=15_000)
    expect(answers(page).last).to_contain_text("Hello. Ask me about your portfolio.")
    wait_idle(page)


def test_e2e_22_low_memory_says_so(browse, stack, viewport):
    """ACHAT-E2E-22, CHAT-FAIL-31."""
    mark = script(stack, viewport, "e22", [{"error": "low_memory"}])
    page = open_chat(browse(person(stack, viewport, "e22")))
    send(page, f"Anything {mark}")
    expect(ending(page)).to_contain_text(
        "The model could not load because the server is low on memory. Try again in a few minutes."
    )
    expect(page.get_by_role("button", name="Retry").last).to_be_visible()
    expect(box(page)).to_be_editable()


def test_e2e_23_server_error_on_send(browse, stack, viewport):
    """ACHAT-E2E-23, CHAT-CONV-19: a 500 keeps the message as Not sent."""
    mark = script(stack, viewport, "e23", [{"text": "Got it."}])
    visit = browse(person(stack, viewport, "e23"))
    visit.guard.expect_refusal(500, r"/api/assistant/conversations/[^/]+/messages$", "scripted")
    page = open_chat(visit)
    send(page, f"Warm up {mark}")
    wait_idle(page)
    failed = {"n": 0}

    def once(route: Route) -> None:
        if route.request.method == "POST" and failed["n"] == 0:
            failed["n"] = 1
            route.fulfill(status=500, body=json.dumps({"detail": "boom"}))
            return
        route.fallback()

    page.route(re.compile(r".*/api/assistant/conversations/[^/]+/messages$"), once)
    box(page).fill(f"This one fails {mark}")
    if touch(page):
        send_button(page).click()
    else:
        box(page).press("Enter")
    failed_bubble = page.locator("app-user-message").filter(has_text="This one fails")
    expect(failed_bubble).to_contain_text("Not sent.")
    box(page).fill(f"This one works {mark}")
    if touch(page):
        send_button(page).click()
    else:
        box(page).press("Enter")
    expect(page.locator("app-user-message").filter(has_text="This one works")).to_be_visible()
    expect(answers(page).last).to_contain_text("Got it.", timeout=20_000)
    expect(send_button(page)).not_to_have_attribute("data-mode", "stop", timeout=20_000)


def test_e2e_24_network_drop_resumes_from_last_event_id(browse, stack, viewport):
    """ACHAT-E2E-24, CHAT-FAIL (resume), CHAT-STREAM-23."""
    desktop_only(viewport)
    mark = script(stack, viewport, "e24", [paragraphs(30)])
    visit = browse(person(stack, viewport, "e24"))
    visit.page.add_init_script(DROPPABLE_STREAMS)
    page = open_chat(visit)
    opens: list[dict[str, str]] = []

    def watch(req: Request) -> None:
        if "/events" in req.url:
            opens.append({"url": req.url, "last": req.headers.get("last-event-id", "")})

    page.on("request", watch)
    send(page, f"Keep going {mark}")
    expect(answers(page).last).to_contain_text("Paragraph 2")
    before = len(opens)
    page.evaluate("window.__dropStreams()")
    expect(answers(page).last).to_contain_text("Paragraph 20", timeout=60_000)
    wait_idle(page, timeout=60_000)
    resumed = [o for o in opens[before:] if o["last"] or "after=" in o["url"]]
    assert resumed, f"the stream did not resume from the last event: {opens}"
    text = answers(page).last.inner_text()
    assert text.count("Paragraph 3 looks") == 1, "a paragraph was shown twice"


def test_e2e_25_quiet_stream_reads_the_stored_chat(browse, stack, viewport):
    """ACHAT-E2E-25, CHAT-STREAM-22."""
    desktop_only(viewport)
    page = open_chat(browse(person(stack, viewport, "e25")))
    send(page, "Answer then go quiet [[scenario:silent_stream]]")
    expect(answers(page).last).to_contain_text("Paragraph 1")
    # No frame comes after the answer: the page reads the stored chat (after
    # 5 s quiet, or "Checking the server" at 20 s) and ends the turn.
    expect(send_button(page)).to_have_attribute("data-mode", "send", timeout=25_000)
    expect(page.locator("app-message-answer [aria-busy='true']")).to_have_count(0)
    expect(status(page)).to_have_count(0)
    expect(page.get_by_text("Reconnecting")).to_have_count(0)


def test_e2e_26_brand_new_chat_first_send(browse, stack, viewport):
    """ACHAT-E2E-26, CHAT-STREAM-16, CHAT-STREAM-17, CHAT-LIST-1."""
    mark = script(stack, viewport, "e26", [paragraphs(3)])
    visit = browse(person(stack, viewport, "e26"))
    page = open_chat(visit)
    send(page, f"My first message {mark}")
    running(page)
    expect(answers(page).last).to_contain_text("Paragraph 1")
    wait_idle(page)
    expect(page).to_have_url(re.compile(r"/assistant/cnv_"))
    if visit.phone:
        page.get_by_role("button", name="Your chats", exact=True).click()
    expect(page.get_by_role("button", name=re.compile("^E2E chat"))).to_be_visible()


def test_e2e_27_second_tab_sees_the_running_turn(browse, stack, viewport):
    """ACHAT-E2E-27, CHAT-STREAM-21."""
    mark = script(stack, viewport, "e27", [{"think": THINK[:10], **paragraphs(40)}])
    visit = browse(person(stack, viewport, "e27"))
    page = open_chat(visit)
    send(page, f"Two tabs {mark}")
    expect(answers(page).last).to_contain_text("Paragraph 2", timeout=20_000)
    expect(page).to_have_url(re.compile(r"/assistant/cnv_"))
    other = visit.context.new_page()
    if visit.phone:
        other.set_viewport_size({"width": 390, "height": 844})
    other.goto(page.url)
    expect(answers(other).last).to_contain_text("Paragraph 1")
    expect(status(other)).to_be_visible()
    expect(status(other)).not_to_contain_text("Waiting for the model")
    expect(other.locator("app-thinking-block")).to_have_count(1)
    wait_idle(page, timeout=60_000)
    wait_idle(other, timeout=60_000)
    assert answers(other).last.inner_text() == answers(page).last.inner_text()


def test_e2e_28_reload_mid_turn(browse, stack, viewport):
    """ACHAT-E2E-28, CHAT-STREAM-21."""
    mark = script(stack, viewport, "e28", [{"think": THINK[:10], **paragraphs(40)}])
    page = open_chat(browse(person(stack, viewport, "e28")))
    send(page, f"Reload me {mark}")
    expect(answers(page).last).to_contain_text("Paragraph 2", timeout=20_000)
    expect(page).to_have_url(re.compile(r"/assistant/cnv_"))
    page.reload()
    expect(answers(page).last).to_contain_text("Paragraph 1")
    expect(page.locator("app-thinking-block")).to_have_count(1)
    expect(status(page)).to_be_visible()
    expect(status(page)).not_to_contain_text("Waiting for the model")
    wait_idle(page, timeout=60_000)
    settle(page)
