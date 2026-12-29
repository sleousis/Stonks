"""ACHAT-E2E-29 to 41: the queue, the composer and its keys
(docs/design/assistant-chat-e2e.md). Hardware-key scenarios run on desktop.
"""

from __future__ import annotations

import base64
import re

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.achat import (
    announcer,
    answers,
    box,
    desktop_only,
    open_chat,
    paragraphs,
    person,
    running,
    script,
    send,
    send_button,
    stop,
    tracked,
    wait_idle,
)

pytestmark = pytest.mark.e2e


@pytest.fixture
def browse(browse):
    """Every turn a scenario leaves running is stopped afterwards."""
    yield from tracked(browse)


#: A 1x1 PNG.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def queue(page: Page):
    return page.get_by_role("region", name="Queued messages")


def keys_ready(page: Page) -> None:
    """The composer of the keys lane is on the page (footer mode pill)."""
    if page.locator("app-composer-footer").count() == 0:
        pytest.xfail("the composer keys lane (#188) is not on this build")


# ---- queue -----------------------------------------------------------------------------


def test_e2e_29_send_while_running_queues(browse, stack, viewport):
    """ACHAT-E2E-29, CHAT-QUEUE-1, CHAT-QUEUE-11."""
    long = script(stack, viewport, "c29", [paragraphs(12)])
    page = open_chat(browse(person(stack, viewport, "c29")))
    send(page, f"First {long}")
    running(page)
    send(page, "Second question")
    expect(queue(page)).to_contain_text("Second question")
    expect(queue(page)).to_have_count(0, timeout=45_000)
    wait_idle(page, timeout=45_000)
    expect(page.locator("app-user-message")).to_have_count(2)
    expect(page.locator("app-user-message .bubble").last).to_contain_text("Second question")


def test_e2e_30_edit_and_remove_a_queued_message(browse, stack, viewport):
    """ACHAT-E2E-30, CHAT-QUEUE (edit, remove)."""
    long = script(stack, viewport, "c30", [paragraphs(25)])
    page = open_chat(browse(person(stack, viewport, "c30")))
    send(page, f"First {long}")
    running(page)
    send(page, "Queued one")
    send(page, "Queued two")
    expect(queue(page)).to_contain_text("Queued two")
    queue(page).get_by_role("button", name="Edit queued message 1").click()
    field = queue(page).get_by_role("textbox")
    field.fill("Queued one, edited")
    queue(page).get_by_role("button", name="Save").click()
    expect(queue(page)).to_contain_text("Queued one, edited")
    queue(page).get_by_role("button", name="Remove queued message 2").click()
    expect(queue(page)).not_to_contain_text("Queued two")
    # The edited row runs when the turn ends.
    expect(page.locator("app-user-message .bubble").last).to_contain_text(
        "Queued one, edited", timeout=90_000
    )
    wait_idle(page)
    expect(page.locator("app-user-message")).to_have_count(2)


def test_e2e_31_queue_keeps_its_order(browse, stack, viewport):
    """ACHAT-E2E-31, CHAT-QUEUE-1."""
    long = script(stack, viewport, "c31", [paragraphs(20)])
    page = open_chat(browse(person(stack, viewport, "c31")))
    send(page, f"First {long}")
    running(page)
    for word in ("Alpha", "Bravo", "Charlie"):
        send(page, word)
    expect(queue(page)).to_contain_text("Charlie")
    expect(page.locator("app-user-message")).to_have_count(4, timeout=90_000)
    wait_idle(page, timeout=60_000)
    bubbles = page.locator("app-user-message .bubble").all_inner_texts()
    assert [b.strip() for b in bubbles[1:]] == ["Alpha", "Bravo", "Charlie"], bubbles


def test_e2e_32_up_takes_the_queue_back(browse, stack, viewport):
    """ACHAT-E2E-32, CHAT-QUEUE-19."""
    desktop_only(viewport)
    long = script(stack, viewport, "c32", [paragraphs(30)])
    page = open_chat(browse(person(stack, viewport, "c32")))
    send(page, f"First {long}")
    running(page)
    send(page, "Take me back")
    expect(queue(page)).to_contain_text("Take me back")
    box(page).press("ArrowUp")
    expect(queue(page)).to_have_count(0)
    expect(box(page)).to_have_value(re.compile("Take me back"))
    stop(page)
    expect(send_button(page)).not_to_have_attribute("data-mode", "stop", timeout=20_000)


# ---- composer and keys ------------------------------------------------------------------


def test_e2e_33_prompt_history(browse, stack, viewport):
    """ACHAT-E2E-33, CHAT-KEY-11 (Up and Down)."""
    desktop_only(viewport)
    page = open_chat(browse(person(stack, viewport, "c33")))
    keys_ready(page)
    send(page, "What is in my portfolio?")
    wait_idle(page)
    field = box(page)
    field.press("ArrowUp")
    expect(field).to_have_value("What is in my portfolio?")
    field.press("ArrowDown")
    expect(field).to_have_value("")


def test_e2e_34_reverse_search(browse, stack, viewport):
    """ACHAT-E2E-34, spec 5.7 history search."""
    desktop_only(viewport)
    page = open_chat(browse(person(stack, viewport, "c34")))
    keys_ready(page)
    send(page, "Show my drawdown")
    wait_idle(page)
    expect(page).to_have_url(re.compile(r"/assistant/cnv_"))
    box(page).press("Alt+r")
    search = page.get_by_role("combobox", name="Search what you asked")
    expect(search).to_be_focused()
    search.press_sequentially("drawdown")
    expect(page.get_by_role("option", name=re.compile("Show my drawdown"))).to_be_visible()
    search.press("Enter")
    expect(box(page)).to_have_value("Show my drawdown")
    expect(box(page)).to_be_focused()


def test_e2e_35_slash_palette(browse, stack, viewport):
    """ACHAT-E2E-35, spec 5.7 palette."""
    desktop_only(viewport)
    page = open_chat(browse(person(stack, viewport, "c35")))
    keys_ready(page)
    field = box(page)
    field.click()
    field.press_sequentially("/")
    palette = page.get_by_role("listbox", name="Commands and skills")
    expect(palette).to_be_visible()
    expect(page.get_by_role("dialog")).to_have_count(0)
    field.press_sequentially("expo")
    expect(palette.locator("[role='option'][aria-selected='true']")).to_contain_text("/export")
    field.press("Escape")
    expect(palette).to_have_count(0)
    expect(field).to_have_value("/expo")


def test_e2e_36_mentions(browse, stack, viewport):
    """ACHAT-E2E-36, spec 5.7 mention picker."""
    desktop_only(viewport)
    page = open_chat(browse(person(stack, viewport, "c36")))
    keys_ready(page)
    field = box(page)
    field.click()
    field.press_sequentially("Check @AAA")
    picker = page.get_by_role("listbox", name="Items to add")
    expect(picker).to_be_visible()
    option = picker.get_by_role("option", name=re.compile("AAA.US"))
    expect(option.first).to_be_visible()
    # Another journey's strategy can hold "aaa" in its name and come first.
    chosen = picker.locator("[role='option'][aria-selected='true']")
    names = picker.get_by_role("option").all_inner_texts()
    at = next(i for i, name in enumerate(names) if "AAA.US" in name)
    for i in range(at):
        field.press("ArrowDown")
        # The page marks the next one a frame later: a press too many wraps round.
        expect(picker.get_by_role("option").nth(i + 1)).to_have_attribute("aria-selected", "true")
    expect(chosen).to_contain_text("AAA.US")
    field.press("Enter")
    expect(picker).to_have_count(0)
    expect(field).to_have_value(re.compile("AAA.US"))


def test_e2e_37_shift_tab_cycles_the_mode(browse, stack, viewport):
    """ACHAT-E2E-37, CHAT-KEY-14, CHAT-A11Y-27."""
    desktop_only(viewport)
    page = open_chat(browse(person(stack, viewport, "c37")))
    keys_ready(page)
    pill = page.locator("app-composer-footer button.mode")
    expect(pill).to_contain_text("Ask before changes")
    box(page).press("Shift+Tab")
    expect(pill).to_contain_text("Changes without asking")
    expect(box(page)).to_be_focused()
    expect(announcer(page)).to_contain_text("Mode: Changes without asking")


def test_e2e_38_question_mark_opens_the_sheet(browse, stack, viewport):
    """ACHAT-E2E-38, CHAT-KEY-11."""
    desktop_only(viewport)
    page = open_chat(browse(person(stack, viewport, "c38")))
    keys_ready(page)
    box(page).click()
    box(page).press("?")
    sheet = page.get_by_role("dialog", name="Keyboard shortcuts")
    expect(sheet).to_be_visible()
    page.keyboard.press("Escape")
    expect(sheet).to_be_hidden()
    expect(box(page)).to_be_focused()
    expect(box(page)).to_have_value("")


def test_e2e_39_ctrl_c_clears_the_draft(browse, stack, viewport):
    """ACHAT-E2E-39, CHAT-KEY-16, CHAT-A11Y-27."""
    desktop_only(viewport)
    page = open_chat(browse(person(stack, viewport, "c39")))
    keys_ready(page)
    field = box(page)
    field.fill("a draft to keep")
    field.press("End")
    field.press("Control+c")
    expect(field).to_have_value("")
    expect(announcer(page)).to_contain_text("Draft cleared")
    field.press("ArrowUp")
    expect(field).to_have_value("a draft to keep")


def test_e2e_40_focus_comes_back(browse, stack, viewport):
    """ACHAT-E2E-40, CHAT-A11Y (focus return)."""
    desktop_only(viewport)
    quick = script(stack, viewport, "c40", [{"text": "Done."}])
    long = script(stack, viewport, "c40b", [paragraphs(40)])
    page = open_chat(browse(person(stack, viewport, "c40")))
    send(page, f"Quick {quick}")
    wait_idle(page)
    expect(box(page)).to_be_focused()
    send(page, f"Long {long}")
    expect(answers(page).last).to_contain_text("Paragraph 1")
    box(page).press("Escape")
    expect(send_button(page)).to_have_attribute("data-mode", "send", timeout=20_000)
    expect(box(page)).to_be_focused()


def test_e2e_41_paste_an_image(browse, stack, viewport):
    """ACHAT-E2E-41, CHAT-PHONE-9, C-KEY-5."""
    page = open_chat(browse(person(stack, viewport, "c41")))
    box(page).focus()
    page.evaluate(
        """(b64) => {
          const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
          const file = new File([bytes], 'image.png', { type: 'image/png' });
          const data = new DataTransfer();
          data.items.add(file);
          const ev = new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true });
          document.querySelector('stk-chat-view app-composer textarea').dispatchEvent(ev);
        }""",
        base64.b64encode(PNG).decode(),
    )
    tray = page.get_by_role("list", name="Attached files")
    expect(tray.locator("img")).to_have_count(1)
    expect(tray).to_contain_text(re.compile(r"Image 1|\.png"))
