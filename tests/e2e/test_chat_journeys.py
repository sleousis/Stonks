"""The chat, end to end against the seeded stack and the scripted fake model
(:mod:`tests.e2e.fake_assistant`), on a desktop and on a 390x844 phone.

Each journey names the requirement IDs it proves (requirements.md). The
module runs on its own stack with order drafts turned on
(``[assistant.envelope] order_tools``), so the drafted-order journey can run
without changing the shared stack.

Covered: ask and stream, a tool card, Stop mid-stream, a drafted order that
needs approval, an image and a text file attached, a skill made and used,
the model offline, and every browser-testable case of the interaction bar:
send while streaming queues, Escape cancels the queue, a second Escape
stops and keeps the partial answer, click to edit and switch versions, Up
edits the last message, Enter and Shift+Enter, paste an image, the
jump-to-latest pill and the draft kept across a reload.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import Visit, serve_stack
from tests.e2e.stack import Person, Stack
from tests.e2e.test_chat_core import esc_esc
from tests.e2e.test_chat_shell import chat_person, open_chip, patch_status

pytestmark = pytest.mark.e2e

#: The phone size the owner checks on (CHAT-OBS-13).
PHONE = {"width": 390, "height": 844}

#: A 1x1 PNG.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    """A stack of its own with order drafts on (the envelope's order tools). Its
    stocks are in USD and it stores no FX rate, so the caps are in USD."""
    import tests.e2e.stack as stack_mod

    original = stack_mod._config_text

    def with_drafts(*args: object, **kwargs: object) -> str:
        return (
            original(*args, **kwargs)  # type: ignore[arg-type]
            + '\n[assistant.envelope]\norder_tools = true\ncap_currency = "USD"\n'
        )

    stack_mod._config_text = with_drafts  # type: ignore[assignment]
    try:
        yield from serve_stack(tmp_path_factory, "chat")
    finally:
        stack_mod._config_text = original  # type: ignore[assignment]


# ---- helpers ---------------------------------------------------------------------


def person_for(stack: Stack, viewport: str, tag: str) -> Person:
    return chat_person(stack, viewport, f"j-{tag}")


def open_chat(visit: Visit) -> Page:
    """The assistant page with the chat view mounted, at the owner's phone size."""
    page = visit.page
    if visit.phone:
        page.set_viewport_size(PHONE)
    page.goto(visit.stack.base_url + "/assistant")
    expect(page.locator("stk-chat-view app-composer textarea")).to_be_visible()
    return page


def box(page: Page):
    return page.locator("stk-chat-view app-composer textarea")


def send_button(page: Page):
    return page.locator("app-composer button.send")


def touch(page: Page) -> bool:
    return bool(page.evaluate("matchMedia('(pointer: coarse)').matches"))


def send(page: Page, text: str) -> None:
    """Type and send: Enter on a hardware keyboard, the Send button on a
    touch keyboard, where Enter is a newline (CHAT-PHONE-6)."""
    before = page.locator("app-user-message").count()
    running = send_button(page).get_attribute("data-mode") == "stop"
    field = box(page)
    field.fill(text)
    if touch(page):
        send_button(page).click()
    else:
        field.press("Enter")
    if not running:
        expect(page.locator("app-user-message")).to_have_count(before + 1)


def stop_and_settle(page: Page) -> None:
    """Stop a running turn and wait until it ends, so the next journey on
    this stack finds the model free."""
    if send_button(page).get_attribute("data-mode") == "stop":
        page.wait_for_timeout(450)  # past Stop's 400 ms guard
        send_button(page).click()
    expect(send_button(page)).not_to_have_attribute("data-mode", "stop", timeout=20_000)


def wait_idle(page: Page, timeout: int = 30_000) -> None:
    """The turn ended: every message has its answer, none is still streaming
    and Send is back."""
    asked = page.locator("app-user-message").count()
    expect(answers(page)).to_have_count(asked, timeout=timeout)
    expect(page.locator("app-message-answer [aria-busy='true']")).to_have_count(0, timeout=timeout)
    expect(send_button(page)).not_to_have_attribute("data-mode", "stop", timeout=timeout)


def answers(page: Page):
    return page.locator("app-message-answer")


def no_sideways_scroll(page: Page) -> None:
    widths = page.evaluate(
        "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
    )
    assert widths[0] <= widths[1], f"page scrolls sideways {widths}"


def shot(page: Page, name: str, viewport: str) -> None:
    """A screenshot for the verify report, when E2E_SHOTS_DIR names a folder
    (not a STONKS_ name: the root conftest strips those from every test)."""
    import os
    from pathlib import Path

    folder = os.environ.get("E2E_SHOTS_DIR")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(folder) / f"{name}-{viewport}.png"))


# ---- ask, stream, tools, stop -------------------------------------------------


def test_ask_and_stream(browse, stack, viewport):
    """CHAT-CONV-19, CHAT-STREAM-4, CHAT-A11Y-5, CHAT-CONV-3, CHAT-PHONE-1:
    the message shows at once, the status line names the phase, the answer
    grows while it streams (aria-busy), Send is Stop meanwhile, and the
    page never scrolls sideways."""
    visit = browse(person_for(stack, viewport, "stream"))
    page = open_chat(visit)
    send(page, "Tell me about Alpha Arcs [[scenario:plain]]")
    expect(page.locator("app-user-message .bubble").last).to_contain_text("Alpha Arcs")
    expect(send_button(page)).to_have_attribute("data-mode", "stop")
    expect(page.locator("app-status-line")).not_to_be_empty()
    expect(page.locator("app-message-answer [aria-busy='true']")).to_have_count(1)
    # From the first words on: until then only the timer moves, and a slow
    # disk on the runner can hold the turn's first writes for seconds.
    expect(answers(page).last).to_contain_text("Paragraph 1", timeout=20_000)
    first = len(answers(page).last.inner_text())
    # A slow runner can hold the next words for seconds.
    for _ in range(20):
        page.wait_for_timeout(500)
        if len(answers(page).last.inner_text()) > first:
            break
    assert len(answers(page).last.inner_text()) > first, "the answer did not grow while streaming"
    shot(page, "01-streaming", viewport)
    wait_idle(page)
    expect(answers(page).last).to_contain_text("Paragraph 5")
    expect(send_button(page)).to_have_attribute("data-mode", "send")
    if not visit.phone:
        expect(box(page)).to_be_focused()
    no_sideways_scroll(page)
    shot(page, "02-answered", viewport)


def test_tool_card(browse, stack, viewport):
    """CHAT-TOOL-1, CHAT-PHONE-7, CHAT-A11Y-8: a read tool shows as a card
    with its friendly label and status, one line until tapped, a disclosure
    with aria-expanded."""
    visit = browse(person_for(stack, viewport, "tool"))
    page = open_chat(visit)
    send(page, "What is in my portfolio? [[scenario:tool_read]]")
    wait_idle(page)
    row = page.locator("app-tool-row").first
    expect(row).to_contain_text("Read your portfolio")
    toggle = row.locator("[aria-expanded]").first
    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(answers(page).last).to_contain_text("holds only cash")
    no_sideways_scroll(page)
    shot(page, "03-tool-card", viewport)


def test_follow_up_chips_fill_the_composer(browse, stack, viewport):
    """CHAT-CONV-17: after an answer, up to three follow-up chips, a
    checking prompt first. A tap puts the text in the message box and sends
    nothing. Once you send again, the earlier chips are gone."""
    visit = browse(person_for(stack, viewport, "follow"))
    page = open_chat(visit)
    send(page, "What is in my portfolio? [[scenario:tool_read]]")
    wait_idle(page)
    chips = page.locator("app-follow-up-chips .chip")
    expect(chips.first).to_have_text("Show the data behind this.")
    assert 1 <= chips.count() <= 3
    expect(page.locator("app-follow-up-chips")).to_contain_text("this portfolio")
    no_sideways_scroll(page)
    shot(page, "03b-follow-ups", viewport)
    asked = page.locator("app-user-message").count()
    chips.first.click()
    expect(box(page)).to_have_value("Show the data behind this.")
    page.wait_for_timeout(300)
    expect(page.locator("app-user-message")).to_have_count(asked)
    # CHAT-KEY-8: Tab in an empty box takes the same chip, unsent. The next Tab
    # moves on, so the box never keeps the keyboard.
    box(page).fill("")
    box(page).press("Tab")
    expect(box(page)).to_have_value("Show the data behind this.")
    expect(page.locator("app-user-message")).to_have_count(asked)
    box(page).press("Tab")
    expect(box(page)).not_to_be_focused()
    send(page, "Thanks [[scenario:plain]]")
    expect(page.locator("app-follow-up-chips")).to_have_count(0)
    wait_idle(page)
    stop_and_settle(page)


def test_stop_mid_stream_keeps_the_partial_answer(browse, stack, viewport):
    """CHAT-QUEUE-4, CHAT-FAIL-5, CHAT-A11Y-4: Stop keeps the partial text,
    labels it Stopped, offers Retry, and Send comes back."""
    visit = browse(person_for(stack, viewport, "stop"))
    page = open_chat(visit)
    send(page, "Long one please [[scenario:long]]")
    expect(answers(page).last).to_contain_text("Paragraph 2", timeout=10_000)
    stop = send_button(page)
    expect(stop).to_have_attribute("data-mode", "stop")
    stop.click()
    expect(page.locator("app-ending-line").last).to_contain_text("Stopped")
    expect(page.get_by_role("button", name="Retry").last).to_be_visible()
    expect(send_button(page)).to_have_attribute("data-mode", "send")
    text = answers(page).last.inner_text()
    assert "Paragraph 1" in text
    assert "Paragraph 60" not in text, "Stop did not stop the stream"
    shot(page, "04-stopped", viewport)


def test_drafted_order_needs_approval(browse, stack, viewport):
    """CHAT-GENUI-1, CHAT-GENUI-7, CHAT-GENUI-18, CHAT-A11Y-16, CHAT-SAFE-1:
    a drafted order is a card with a PAPER stamp, Review in Approvals and
    Discard of equal weight, and no Approve button. Approvals lists it."""
    person = person_for(stack, viewport, "draft")
    visit = browse(person)
    resp = visit.api(
        "POST",
        "/api/portfolios",
        data=json.dumps({"name": "Chat paper book", "initial_cash": 10000}),
        headers={"Content-Type": "application/json"},
    )
    assert resp.ok, resp.text()
    page = open_chat(visit)
    send(page, "Draft a buy of one Alpha Arcs [[scenario:suggest_order]]")
    # A new chat starts in Ask before changes (spec 5.5): the draft asks first.
    ask = page.locator("app-confirm-card section[role='group']")
    expect(ask).to_be_visible(timeout=20_000)
    ask.get_by_role("button").first.click()
    wait_idle(page)
    card = page.locator("app-suggested-order-card").first
    expect(card).to_be_visible()
    expect(card).to_contain_text("PAPER")
    review = card.get_by_role("link", name=re.compile("Review in Approvals"))
    if review.count() == 0:
        review = card.get_by_role("button", name=re.compile("Review in Approvals"))
    discard = card.get_by_role("button", name=re.compile("Discard"))
    expect(review).to_be_visible()
    expect(discard).to_be_visible()
    a, b = review.bounding_box(), discard.bounding_box()
    assert a and b and abs(a["height"] - b["height"]) < 2, (a, b)
    expect(page.get_by_role("button", name=re.compile("^Approve"))).to_have_count(0)
    label = card.get_attribute("aria-label") or card.locator("[aria-label]").first.get_attribute(
        "aria-label"
    )
    assert label and label.startswith("PAPER"), label
    # CHAT-PHONE-3: nothing in the card is cut off or pushed past its edge.
    over = card.evaluate(
        """(c) => { const r = c.getBoundingClientRect();
          return [...c.querySelectorAll('*')].filter((e) => {
            const b = e.getBoundingClientRect();
            return b.width > 0 && !e.closest('.visually-hidden') && (b.right > r.right + 1 || e.scrollWidth > e.clientWidth + 1
              && getComputedStyle(e).overflowX === 'hidden');
          }).map((e) => e.tagName.toLowerCase() + '.' + [...e.classList].join('.')).slice(0, 8); }"""
    )
    assert over == [], f"draft card overflows: {over}"
    shot(page, "05-draft-card", viewport)
    review.click()
    expect(page).to_have_url(re.compile(r"/tickets|/approvals"))
    expect(page.get_by_text("AAA.US").first).to_be_visible()


# ---- attachments, skills, model offline ------------------------------------------


def test_attach_an_image_and_a_text_file(browse, stack, viewport):
    """CHAT-CONV-5, CHAT-ATT-1, CHAT-ATT-2, CHAT-ATT-11: an image and a text
    file upload as chips (name, size, thumbnail), send with the message and
    show on the sent bubble."""
    visit = browse(person_for(stack, viewport, "attach"))
    page = open_chat(visit)
    files = page.locator("app-attach-menu input[type=file]").last
    files.set_input_files(
        [
            {"name": "chart.png", "mimeType": "image/png", "buffer": PNG},
            {"name": "notes.txt", "mimeType": "text/plain", "buffer": b"Watch AAA.US closely."},
        ]
    )
    tray = page.get_by_role("list", name="Attached files")
    expect(tray).to_contain_text("chart.png")
    expect(tray).to_contain_text("notes.txt")
    expect(tray.locator("img")).to_have_count(1)
    shot(page, "06-attachments", viewport)
    send(page, "What do these say?")
    expect(page.locator("app-user-message").last).to_contain_text("What do these say?")
    expect(page.locator("app-user-message .att").last).to_contain_text("2")
    wait_idle(page)
    expect(answers(page)).to_have_count(1)


def test_paste_an_image(browse, stack, viewport):
    """CHAT-PHONE-9, CHAT-CONV-5: a pasted screenshot becomes an image chip."""
    visit = browse(person_for(stack, viewport, "paste"))
    page = open_chat(visit)
    box(page).focus()
    page.evaluate(
        """(b64) => {
          const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
          const file = new File([bytes], 'screenshot.png', { type: 'image/png' });
          const data = new DataTransfer();
          data.items.add(file);
          const ev = new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true });
          document.querySelector('stk-chat-view app-composer textarea').dispatchEvent(ev);
        }""",
        base64.b64encode(PNG).decode(),
    )
    tray = page.get_by_role("list", name="Attached files")
    expect(tray).to_contain_text(re.compile(r"\.png"))
    expect(tray.locator("img")).to_have_count(1)


def test_create_and_use_a_skill(browse, stack, viewport):
    """CHAT-SKILL-1, CHAT-SKILL-8, CHAT-LIST-5: a new skill is saved, picked
    from the "/" menu and shown on the chat."""
    visit = browse(person_for(stack, viewport, "skill"))
    page = open_chat(visit)
    open_chip(page, viewport, "^Skill: ", "Skill")
    page.get_by_role("button", name="New skill").click()
    page.get_by_label("Name").fill("close-check")
    page.get_by_label("Description").fill("Check the last close")
    page.get_by_label("Instructions").fill("Read the last close and say it plainly.")
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("Saved close-check, version 1.")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_have_count(0)
    field = box(page)
    field.click()
    field.press_sequentially("/close")
    # The palette is an inline list above the box, not a dialog (spec 5.7, F9).
    palette = page.get_by_role("listbox", name="Commands and skills")
    expect(palette).to_contain_text("close-check")
    palette.get_by_role("option", name=re.compile("close-check")).click()
    chip = "^Skill: close-check" if viewport != "phone" else "^Chat settings: .*close-check"
    expect(page.get_by_role("button", name=re.compile(chip))).to_be_visible()
    shot(page, "07-skill", viewport)
    send(page, "What closed last?")
    wait_idle(page)
    expect(answers(page)).to_have_count(1)


def test_model_offline_is_clear_and_the_page_stays_usable(browse, stack, viewport):
    """CHAT-FAIL-2, CHAT-CONV-22: with the model offline Send says why, the
    composer still takes text and the chat list still works."""
    visit = browse(person_for(stack, viewport, "offline"))
    page = visit.page
    if visit.phone:
        page.set_viewport_size(PHONE)

    def down(body: dict) -> None:
        body["modelReachable"] = False
        body["reachable"] = False
        body["modelError"] = {"code": "connection_refused", "message": "The model is not running."}

    patch_status(page, down)
    page.goto(stack.base_url + "/assistant")
    expect(page.get_by_text(re.compile(r"The model is offline")).first).to_be_visible()
    field = box(page)
    expect(field).to_be_visible()
    field.fill("Hello?")
    expect(field).to_have_value("Hello?")
    expect(send_button(page)).to_have_attribute("aria-disabled", "true")
    field.press("Enter")
    expect(page.locator("app-user-message")).to_have_count(0)
    if visit.phone:
        page.get_by_role("button", name="Your chats").click()
    expect(page.get_by_role("heading", name=re.compile("^Chats"))).to_be_visible()
    expect(page.get_by_role("searchbox", name="Search chats")).to_be_enabled()
    shot(page, "08-model-offline", viewport)
    no_sideways_scroll(page)


def test_model_error_mid_turn_is_plain(browse, stack, viewport):
    """CHAT-FAIL-1, CHAT-FAIL-15: a model that refuses the call ends the
    turn in a plain error, never a crash, and the next message still works."""
    visit = browse(person_for(stack, viewport, "down"))
    page = open_chat(visit)
    send(page, "Hello [[scenario:down]]")
    wait_idle(page)
    expect(answers(page).last).to_contain_text(re.compile(r"model|could not|try", re.I))
    shot(page, "09-model-error", viewport)
    send(page, "Hello again")
    wait_idle(page)
    expect(answers(page).last).to_contain_text("Hello. Ask me about your portfolio.")


# ---- the interaction bar ----------------------------------------------------------


def test_send_while_streaming_queues_up_takes_it_back_and_escape_stops(browse, stack, viewport):
    """CHAT-QUEUE-1, CHAT-QUEUE, CHAT-KEY (spec 5.4): a message sent while
    streaming joins the visible queue, Up in the empty box takes it back,
    and Escape stops the answer and keeps the partial answer."""
    if viewport == "phone":
        pytest.skip("Escape needs a hardware keyboard")
    visit = browse(person_for(stack, viewport, "queue"))
    page = open_chat(visit)
    send(page, "First [[scenario:long]]")
    expect(answers(page).last).to_contain_text("Paragraph 1", timeout=10_000)
    send(page, "Second question")
    queue = page.get_by_role("region", name="Queued messages")
    expect(queue).to_contain_text("Second question")
    shot(page, "10-queued", viewport)
    box(page).press("ArrowUp")
    expect(queue).to_have_count(0)
    expect(box(page)).to_have_value(re.compile("Second question"))
    box(page).press("Escape")
    expect(page.locator("app-ending-line").last).to_contain_text("Stopped")
    assert "Paragraph 1" in answers(page).last.inner_text()
    expect(box(page)).to_have_value(re.compile("Second question"))
    shot(page, "11-escape-stopped", viewport)


def test_queued_message_starts_after_the_turn(browse, stack, viewport):
    """CHAT-QUEUE-1, CHAT-QUEUE-11: a queued message runs when the turn ends."""
    visit = browse(person_for(stack, viewport, "queue-run"))
    page = open_chat(visit)
    send(page, "First [[scenario:plain]]")
    expect(send_button(page)).to_have_attribute("data-mode", "stop")
    box(page).fill("Then this")
    expect(send_button(page)).to_have_attribute("data-mode", "queue")
    send_button(page).click()
    queue = page.get_by_role("region", name="Queued messages")
    expect(queue).to_contain_text("Then this")
    expect(queue).to_have_count(0, timeout=30_000)
    wait_idle(page)
    expect(page.locator("app-user-message")).to_have_count(2)
    expect(answers(page)).to_have_count(2)


def test_click_to_edit_and_switch_versions(browse, stack, viewport):
    """CHAT-QUEUE-5, CHAT-QUEUE-6, CHAT-QUEUE-7, CHAT-A11Y-23: Edit opens the
    message, Escape restores it, a sent edit makes version 2 of 2 and the
    arrows switch back to 1 of 2 with the old answer."""
    visit = browse(person_for(stack, viewport, "edit"))
    page = open_chat(visit)
    send(page, "Hello there")
    wait_idle(page)
    if visit.phone:
        page.get_by_role("button", name="Edit message").last.click()
    else:
        page.locator("app-user-message .bubble").last.click()
    editor = page.get_by_label("Edit your message")
    expect(editor).to_be_visible()
    editor.fill("Changed my mind")
    if not visit.phone:
        editor.press("Escape")
        expect(editor).to_have_count(0)
        expect(page.locator("app-user-message .bubble").last).to_contain_text("Hello there")
        page.locator("app-user-message .bubble").last.click()
        editor = page.get_by_label("Edit your message")
    editor.fill("Second try")
    page.get_by_role("button", name="Send edit").click()
    group = page.get_by_role("group", name="Version 2 of 2")
    expect(group).to_be_visible(timeout=20_000)
    wait_idle(page)
    expect(page.locator("app-user-message .bubble").last).to_contain_text("Second try")
    expect(answers(page)).to_have_count(1)
    shot(page, "12-version-2", viewport)
    group.get_by_role("button", name="Previous version").click()
    expect(page.get_by_role("group", name="Version 1 of 2")).to_be_visible()
    expect(page.locator("app-user-message .bubble").last).to_contain_text("Hello there")
    expect(answers(page).last).to_contain_text("Hello. Ask me about your portfolio.")
    page.get_by_role("button", name="Next version").click()
    expect(page.get_by_role("group", name="Version 2 of 2")).to_be_visible()
    expect(page.locator("app-user-message .bubble").last).to_contain_text("Second try")


def test_esc_esc_opens_rewind_and_restore_edits_in_place(browse, stack, viewport):
    """CHAT-KEY (spec 5.3, 5.8): Esc Esc in an empty box opens Rewind, and
    Restore conversation opens that message for an edit in place."""
    if viewport == "phone":
        pytest.skip("Esc needs a hardware keyboard")
    visit = browse(person_for(stack, viewport, "up"))
    page = open_chat(visit)
    send(page, "First message")
    wait_idle(page)
    esc_esc(box(page))
    sheet = page.get_by_role("dialog", name="Go back to")
    expect(sheet).to_be_visible()
    sheet.get_by_role("button", name=re.compile("First message")).click()
    sheet.get_by_role("button", name="Restore conversation").click()
    editor = page.get_by_label("Edit your message")
    expect(editor).to_be_visible()
    expect(editor).to_have_value("First message")
    editor.press("Escape")
    expect(editor).to_have_count(0)


def test_enter_sends_and_shift_enter_adds_a_line(browse, stack, viewport):
    """CHAT-CONV-2, CHAT-PHONE-6: on a hardware keyboard Shift+Enter is a
    newline and Enter sends; on a touch keyboard Enter is a newline."""
    visit = browse(person_for(stack, viewport, "enter"))
    page = open_chat(visit)
    field = box(page)
    if visit.phone:
        field.tap()
        expect(field).to_have_attribute("enterkeyhint", "enter")
        field.press_sequentially("line one")
        field.press("Enter")
        expect(field).to_have_value("line one\n")
        expect(page.locator("app-user-message")).to_have_count(0)
        send_button(page).tap()
        expect(page.locator("app-user-message")).to_have_count(1)
        return
    field.click()
    field.press_sequentially("line one")
    field.press("Shift+Enter")
    field.press_sequentially("line two")
    expect(field).to_have_value("line one\nline two")
    expect(page.locator("app-user-message")).to_have_count(0)
    field.press("Enter")
    expect(page.locator("app-user-message .bubble").last).to_contain_text("line two")
    expect(field).to_have_value("")


def test_jump_to_latest_pill(browse, stack, viewport):
    """CHAT-STREAM-2, CHAT-STREAM-3, CHAT-A11Y-3: the transcript follows new
    text while the reader is at the end; scrolled up during a turn it stops
    following and the pill shows; tapping it goes back to the end."""
    visit = browse(person_for(stack, viewport, "pill"))
    page = open_chat(visit)
    # The scroll scenario streams for about 40 s, so a slow CI runner is
    # still mid-turn when the reader scrolls up (the pill shows only then).
    send(page, "Long one [[scenario:scroll]]")
    expect(answers(page).last).to_contain_text("Paragraph 10", timeout=20_000)
    gap = """() => { const s = document.querySelector('stk-chat-view .scroller');
      return [s.scrollHeight - s.scrollTop - s.clientHeight, s.scrollHeight > s.clientHeight]; }"""
    left, overflows = page.evaluate(gap)
    assert overflows, "the transcript does not scroll inside the chat view"
    assert left <= 60, f"not following the stream: {left}px from the end"
    # The reader scrolls up: a wheel on the transcript, then the move. A
    # scroll with no wheel, touch, key or pointer press is not the reader.
    page.locator("stk-chat-view .scroller").evaluate(
        "el => { el.dispatchEvent(new WheelEvent('wheel', { deltaY: -400, bubbles: true }));"
        " el.scrollTo({ top: 0 }); }"
    )
    pill = page.get_by_role("button", name="Jump to latest")
    expect(pill).to_be_visible(timeout=10_000)
    box_ = pill.bounding_box()
    assert box_ and box_["height"] >= 44, box_
    first = page.evaluate("() => document.querySelector('stk-chat-view .scroller').scrollTop")
    assert first < 200, "the transcript jumped back to the end while scrolled up"
    shot(page, "13-jump-pill", viewport)
    pill.click()
    expect(pill).to_have_count(0)
    # The jump is a smooth scroll: wait until it reaches the end, no fixed sleep.
    page.wait_for_function(f"() => ({gap})()[0] <= 60", timeout=10_000)
    stop_and_settle(page)


def test_draft_text_is_kept_across_a_reload(browse, stack, viewport):
    """CHAT-CONV-4: the unsent text of a chat survives a reload."""
    visit = browse(person_for(stack, viewport, "draft-keep"))
    page = open_chat(visit)
    send(page, "Hello")
    wait_idle(page)
    url = page.url
    box(page).fill("Half a thought about Alpha Arcs")
    page.wait_for_timeout(600)  # past the 300 ms save debounce
    page.goto(url)
    expect(box(page)).to_have_value("Half a thought about Alpha Arcs")


def test_editing_waits_while_a_turn_runs(browse, stack, viewport):
    """CHAT-QUEUE-15: Edit during a turn says why it waits."""
    visit = browse(person_for(stack, viewport, "edit-wait"))
    page = open_chat(visit)
    send(page, "First [[scenario:long]]")
    expect(answers(page).last).to_contain_text("Paragraph 1", timeout=10_000)
    edit = page.get_by_role("button", name="Edit message").last
    expect(edit).to_have_attribute("aria-disabled", "true")
    edit.click(force=True)  # people can press an aria-disabled button; Playwright waits by default
    expect(page.get_by_text("Wait for the answer or stop it to edit.").first).to_be_visible()
    expect(page.get_by_label("Edit your message")).to_have_count(0)
    stop_and_settle(page)
    expect(page.locator("app-ending-line").last).to_contain_text("Stopped")
