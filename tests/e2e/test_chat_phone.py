"""The assistant on a phone (CHAT-PHONE-1, CHAT-PHONE-3, CHAT-PHONE-9,
CHAT-A11Y-3): one screen at a time, no sideways scroll from 360 to 430 px,
every touch target at least 44 by 44 px, the attach menu's phone rows, and
the bottom nav stepping aside while you type.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.test_chat_shell import chat_person, open_assistant, seed_chat

pytestmark = pytest.mark.e2e

#: Small targets the sweep may skip: inline text links inside a sentence
#: (WCAG 2.5.8 exempts them).
SWEEP = """
() => [...document.querySelectorAll('app-assistant-page button, app-assistant-page a[href], app-assistant-page input:not([type=hidden]):not(.visually-hidden), app-assistant-page textarea')]
  .filter((el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && !el.closest('dialog:not([open])') && !el.classList.contains('link');
  })
  .map((el) => {
    const r = el.getBoundingClientRect();
    return { name: (el.getAttribute('aria-label') || el.textContent || el.id || el.tagName).trim().slice(0, 40), w: Math.round(r.width), h: Math.round(r.height) };
  })
  .filter((t) => t.w < 44 || t.h < 44)
"""


@pytest.fixture
def phone_only(viewport):
    if viewport != "phone":
        pytest.skip("phone layout")


def test_list_is_its_own_screen(browse, stack, viewport, phone_only):
    """CHAT-PHONE-1: the list button shows the list; a row opens the chat."""
    person = chat_person(stack, viewport, "phone-list")
    visit = browse(person)
    seed_chat(visit, "Phone chat")
    page = open_assistant(visit)
    expect(page.get_by_role("heading", name="Chats")).to_be_hidden()
    page.get_by_role("button", name="Your chats", exact=True).click()
    expect(page.get_by_role("heading", name="Chats")).to_be_visible()
    page.get_by_role("button", name=re.compile("^Phone chat")).click()
    expect(page.get_by_role("heading", name="Chats")).to_be_hidden()
    expect(page.locator("#chat-title")).to_have_text("Phone chat")


@pytest.mark.parametrize("width", [360, 375, 390, 430])
def test_no_sideways_scroll(browse, stack, viewport, phone_only, width):
    """CHAT-PHONE-1: no sideways scroll at phone widths, list and chat."""
    person = chat_person(stack, viewport, f"phone-width-{width}")
    visit = browse(person)
    seed_chat(visit, "A chat with a rather long title that must truncate on a small phone")
    visit.page.set_viewport_size({"width": width, "height": 640})
    page = open_assistant(visit)
    for screen in ("chat", "list"):
        if screen == "list":
            page.get_by_role("button", name="Your chats", exact=True).click()
        scroll, client = page.evaluate(
            "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
        )
        assert scroll <= client, f"{screen} scrolls sideways at {width}px ({scroll} in {client})"


def test_touch_targets_are_44px(browse, stack, viewport, phone_only):
    """CHAT-A11Y-3: every target on the page at 360x640 is at least 44 by 44 px."""
    person = chat_person(stack, viewport, "phone-targets")
    visit = browse(person)
    seed_chat(visit, "Target chat")
    visit.page.set_viewport_size({"width": 360, "height": 640})
    page = open_assistant(visit)
    small = page.evaluate(SWEEP)
    page.get_by_role("button", name="Your chats", exact=True).click()
    page.get_by_role("button", name="More for Target chat").click()
    small += page.evaluate(SWEEP)
    assert not small, f"targets under 44px: {small}"


def test_attach_menu_rows(browse, stack, viewport, phone_only):
    """CHAT-PHONE-9: Camera, Photos, Files and Tools on a phone, with the limits."""
    person = chat_person(stack, viewport, "phone-attach")
    visit = browse(person)
    page = open_assistant(visit)
    page.get_by_role("button", name="Add files or tools").click()
    sheet = page.get_by_role("dialog", name="Add to your message")
    for row in ("Camera", "Photos", "Files", "Tools"):
        expect(sheet.get_by_role("button", name=row, exact=True)).to_be_visible()
    expect(sheet.get_by_text("Up to 5 files, 50 MB each. Video up to 60 s.")).to_be_visible()


def test_bottom_nav_steps_aside_while_typing(browse, stack, viewport, phone_only):
    """Spec 9.8: the bottom nav hides while the composer has focus, only here."""
    person = chat_person(stack, viewport, "phone-nav")
    visit = browse(person)
    page = open_assistant(visit)
    nav = page.locator("app-bottom-nav nav.bottom-nav")
    expect(nav).to_be_visible()
    page.locator("app-assistant-page textarea").first.focus()
    expect(nav).to_be_hidden()
    page.locator("#chat-title").click()
    expect(nav).to_be_visible()
    visit.go("/")
    expect(nav).to_be_visible()


def test_title_keeps_room_beside_the_chips(browse, stack, viewport, phone_only):
    """F17: on a phone the chat's title stays readable, not cut to a letter or two."""
    person = chat_person(stack, viewport, "phone-title")
    visit = browse(person)
    chat_id = seed_chat(visit, "Quarterly drawdown review for the paper book")
    visit.page.set_viewport_size({"width": 390, "height": 844})
    page = open_assistant(visit, f"/assistant/{chat_id}")
    title = page.locator("#chat-title")
    expect(title).to_be_visible()
    box = title.bounding_box()
    assert box is not None and box["width"] >= 180, f"title squeezed to {box}"
