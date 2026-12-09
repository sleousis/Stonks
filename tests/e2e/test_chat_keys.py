"""The composer's keys, end to end (spec 5): the slash palette, the "?"
shortcut sheet, prompt history with Up and Esc Esc, history search, the
mode cycle and the phone footer. Hardware-key journeys run on desktop; the
footer journey runs on a phone, where every key action has a tap.

The stack serves the assistant from :mod:`tests.e2e.fake_assistant`.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import Visit
from tests.e2e.test_chat_core import chat_view, composer, esc_esc, send
from tests.e2e.test_chat_shell import chat_person

pytestmark = pytest.mark.e2e

PHONE = {"width": 390, "height": 844}


def desktop_only(viewport: str) -> None:
    if viewport == "phone":
        pytest.skip("hardware keys are a desktop journey")


def wait_idle(page: Page, timeout: int = 30_000) -> None:
    """The turn ended: every message has its answer, none still streams and
    Send is back. Counting answers first keeps the idle checks from passing
    before the turn starts on a slow runner."""
    expect(page.locator("app-user-message").first).to_be_visible(timeout=timeout)
    asked = page.locator("app-user-message").count()
    expect(page.locator("app-message-answer")).to_have_count(asked, timeout=timeout)
    expect(page.locator("app-message-answer [aria-busy='true']")).to_have_count(0, timeout=timeout)
    expect(page.locator("app-composer button.send")).not_to_have_attribute(
        "data-mode", "stop", timeout=timeout
    )


def open_keys(visit: Visit) -> Page:
    page = chat_view(visit)
    composer(page).click()
    return page


def test_slash_palette_filters_by_word_start_and_sends_a_typo(browse, stack, viewport):
    """Spec 5.7, acceptance 5.10.4: "/" opens an inline list (no dialog),
    "/expo" highlights /export, a typo highlights nothing and Esc closes."""
    desktop_only(viewport)
    page = open_keys(browse(chat_person(stack, viewport, "keys-palette")))
    box = composer(page)
    box.press_sequentially("/")
    palette = page.get_by_role("listbox", name="Commands and skills")
    expect(palette).to_be_visible()
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(palette.get_by_role("option").first).to_contain_text("/new")
    box.press_sequentially("expo")
    expect(palette.locator("[role='option'][aria-selected='true']")).to_contain_text("/export")
    box.press_sequentially("x")
    expect(page.get_by_text('No commands match "expox"')).to_be_visible()
    expect(box).not_to_have_attribute("aria-activedescendant", re.compile(".+"))
    box.press("Escape")
    expect(page.get_by_role("listbox", name="Commands and skills")).to_have_count(0)
    expect(box).to_have_value("/expox")


def test_question_mark_opens_the_shortcut_sheet(browse, stack, viewport):
    """Spec 5.3: "?" in an empty box opens the shortcut sheet with every key."""
    desktop_only(viewport)
    page = open_keys(browse(chat_person(stack, viewport, "keys-sheet")))
    composer(page).press("?")
    sheet = page.get_by_role("dialog", name="Keyboard shortcuts")
    expect(sheet).to_be_visible()
    expect(sheet).to_contain_text("Esc Esc")
    expect(sheet).to_contain_text("Alt+R")
    expect(sheet).to_contain_text("Shift+Tab or Alt+M")
    page.keyboard.press("Escape")
    expect(sheet).to_be_hidden()
    expect(composer(page)).to_have_value("")


def test_up_walks_history_and_esc_esc_clears_then_up_restores(browse, stack, viewport):
    """Spec 5.3, acceptance 5.10.2: Up brings back what you sent; Esc Esc
    clears a draft and Up brings the cleared draft back first."""
    desktop_only(viewport)
    page = open_keys(browse(chat_person(stack, viewport, "keys-history")))
    send(page, "What is in my portfolio?")
    wait_idle(page)
    box = composer(page)
    box.press("ArrowUp")
    expect(box).to_have_value("What is in my portfolio?")
    box.press("ArrowDown")
    expect(box).to_have_value("")
    box.fill("half a thought")
    esc_esc(box)
    expect(box).to_have_value("")
    box.press("ArrowUp")
    expect(box).to_have_value("half a thought")


def test_ctrl_c_clears_the_draft_and_up_brings_it_back(browse, stack, viewport):
    """CHAT-KEY-16: Ctrl+C with nothing selected clears the box and says so;
    Up brings the cleared draft back. With text selected it stays a copy."""
    desktop_only(viewport)
    page = open_keys(browse(chat_person(stack, viewport, "keys-ctrl-c")))
    box = composer(page)
    box.fill("a draft to keep")
    box.press("End")
    box.press("Control+c")
    expect(box).to_have_value("")
    expect(page.locator("stk-announcer [role='status']")).to_contain_text("Draft cleared")
    box.press("ArrowUp")
    expect(box).to_have_value("a draft to keep")
    box.press("Control+a")
    box.press("Control+c")
    expect(box).to_have_value("a draft to keep")


def test_history_search_puts_a_match_in_the_box(browse, stack, viewport):
    """Spec 5.7: Alt+R opens history search; typing filters, Enter takes it."""
    desktop_only(viewport)
    page = open_keys(browse(chat_person(stack, viewport, "keys-search")))
    send(page, "Show my drawdown")
    wait_idle(page)
    # The first answer moves the page to the new chat's address; wait for it.
    expect(page).to_have_url(re.compile(r"/assistant/cnv_"))
    page.wait_for_timeout(500)
    composer(page).press("Alt+r")
    search = page.get_by_role("combobox", name="Search what you asked")
    expect(search).to_be_focused()
    search.press_sequentially("drawdown")
    expect(page.get_by_role("option", name=re.compile("Show my drawdown"))).to_be_visible()
    search.press("Enter")
    expect(composer(page)).to_have_value("Show my drawdown")
    expect(composer(page)).to_be_focused()


def test_shift_tab_cycles_the_mode(browse, stack, viewport):
    """Spec 5.5: Shift+Tab in an empty box changes the footer's mode pill."""
    desktop_only(viewport)
    page = open_keys(browse(chat_person(stack, viewport, "keys-mode")))
    pill = page.locator("app-composer-footer button.mode")
    expect(pill).to_contain_text("Ask before changes")
    composer(page).press("Shift+Tab")
    expect(pill).to_contain_text("Changes without asking")
    expect(composer(page)).to_be_focused()
    # The change is said once through the page's polite announcer (spec 5.9).
    expect(page.locator("stk-announcer [role='status']")).to_contain_text(
        "Mode: Changes without asking"
    )


def test_phone_footer_reaches_every_key_action(browse, stack, viewport):
    """Spec 5.6, acceptance 5.10.8: on a phone the mode pill is 44 px, More
    holds Show all steps, History and Shortcuts, and nothing scrolls sideways."""
    if viewport != "phone":
        pytest.skip("phone layout")
    visit = browse(chat_person(stack, viewport, "keys-phone"))
    page = visit.page
    page.set_viewport_size(PHONE)
    page = chat_view(visit)
    pill = page.locator("app-composer-footer button.mode")
    box = pill.bounding_box()
    assert box is not None and box["height"] >= 44
    more = page.locator("app-composer-footer button.more")
    more.click()
    footer = page.locator("app-composer-footer")
    expect(footer.get_by_role("switch", name="Show all steps")).to_be_visible()
    expect(footer.get_by_role("button", name="History")).to_be_visible()
    page.locator("app-composer-footer").get_by_role("button", name="Shortcuts").click()
    expect(page.get_by_role("dialog", name="Keyboard shortcuts")).to_be_visible()
    width = page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert width <= 0


#: Each shortcut row's two cells: the keys cell and the "What it does" cell.
_SHEET_CELLS = """
dlg => [...dlg.querySelectorAll('tbody tr')].map(r => {
  const [k, w] = r.querySelectorAll('td');
  return { keys: k.getBoundingClientRect().width, what: w.getBoundingClientRect().width,
           right: w.getBoundingClientRect().right, edge: dlg.getBoundingClientRect().right };
})
"""


def test_shortcut_sheet_reads_at_every_width(browse, stack, viewport):
    """CHAT-KEY-6: every row's "What it does" cell has room to read, beside
    or under its keys, and nothing runs past the sheet's edge."""
    visit = browse(chat_person(stack, viewport, "keys-sheet-width"))
    page = visit.page
    if viewport == "phone":
        page.set_viewport_size(PHONE)
    page = chat_view(visit)
    if viewport == "phone":
        page.locator("app-composer-footer button.more").click()
        page.locator("app-composer-footer").get_by_role("button", name="Shortcuts").click()
    else:
        composer(page).click()
        composer(page).press("?")
    sheet = page.get_by_role("dialog", name="Keyboard shortcuts")
    expect(sheet).to_be_visible()
    page.wait_for_timeout(300)  # the sheet's slide-in
    rows = sheet.evaluate(_SHEET_CELLS)
    assert rows
    for r in rows:
        assert r["what"] >= 160, f"description squeezed to {r['what']} px"
        assert r["right"] <= r["edge"] + 1, "a row runs past the sheet"


def test_phone_bar_shows_the_whole_model_name(browse, stack, viewport):
    """CHAT-PHONE-19: at 390 px the bar shows the model's whole name; Expand
    moves into the footer's More to make room, and still works."""
    if viewport != "phone":
        pytest.skip("phone layout")
    visit = browse(chat_person(stack, viewport, "keys-phone-model"))
    page = visit.page
    page.set_viewport_size(PHONE)
    page = chat_view(visit)
    trigger = page.locator("app-composer app-model-picker .trigger")
    expect(trigger).to_be_visible()
    # The model name differs by setup (Gemma 4 12B here, e2e-keyword on CI).
    expect(trigger).to_have_text(re.compile(r"\w"))
    cut = trigger.evaluate(
        "t => [...t.querySelectorAll('*')].concat([t]).some(e => e.scrollWidth > e.clientWidth + 1)"
    )
    assert not cut, "the model name is cut short"
    # It still fits while an answer runs and Send turns into Stop.
    send(page, "Tell me a long story [[scenario:long]]")
    expect(page.locator("app-composer .send[data-mode='stop']")).to_be_visible()
    assert not trigger.evaluate(
        "t => [...t.querySelectorAll('*')].concat([t]).some(e => e.scrollWidth > e.clientWidth + 1)"
    ), "the model name is cut short while an answer runs"
    page.keyboard.press("Escape")
    expect(page.locator("app-composer .tool.expand")).to_be_hidden()
    page.locator("app-composer-footer button.more").click()
    page.locator("app-composer-footer").get_by_role("button", name="Expand").click()
    expect(page.locator("app-composer .box.expanded")).to_have_count(1)
    page.locator("app-composer-footer button.more").click()
    page.locator("app-composer-footer").get_by_role("button", name="Model").click()
    expect(page.locator("app-model-picker .panel")).to_be_visible()
