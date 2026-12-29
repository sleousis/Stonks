"""ACHAT-E2E-42 to 58: the chat list, accessibility, the phone, permissions
and Greek (docs/design/assistant-chat-e2e.md).
"""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.achat import (
    answers,
    box,
    desktop_only,
    ending,
    open_chat,
    paragraphs,
    person,
    record_announcer,
    said,
    script,
    send,
    send_button,
    status,
    stop,
    tool_rows,
    tracked,
    wait_idle,
)
from tests.e2e.conftest import Visit
from tests.e2e.test_chat_shell import seed_chat, show_list

pytestmark = pytest.mark.e2e


@pytest.fixture
def browse(browse):
    """Every turn a scenario leaves running is stopped afterwards."""
    yield from tracked(browse)


THINK = [f"Weighing point {i + 1}. " for i in range(30)]
ENABLE = {"tools": [{"name": "enable_tool_category", "args": {"category": "alerts"}}]}
ALERT = {
    "name": "create_price_alert",
    "args": {"ticker": "AAA.US", "condition": "crosses_above", "level": 500},
}


def rows(page: Page, title: str):
    return page.get_by_role("button", name=re.compile(f"^{re.escape(title)}"))


def list_screen(visit: Visit) -> None:
    show_list(visit)


# ---- chat list -----------------------------------------------------------------------


def test_e2e_42_title_after_the_first_turn(browse, stack, viewport):
    """ACHAT-E2E-42, CHAT-LIST-1 (automatic title)."""
    mark = script(stack, viewport, "l42", [{"text": "Short answer."}])
    visit = browse(person(stack, viewport, "l42"))
    page = open_chat(visit)
    send(page, f"Name this chat {mark}")
    wait_idle(page)
    list_screen(visit)
    expect(rows(page, "E2E chat")).to_be_visible()


@pytest.mark.xfail(reason="the chat list marks a running chat (Answering) but has no unread mark")
def test_e2e_43_unread(browse, stack, viewport):
    """ACHAT-E2E-43."""
    mark = script(stack, viewport, "l43", [paragraphs(4)])
    visit = browse(person(stack, viewport, "l43"))
    seed_chat(visit, "Other chat")
    page = open_chat(visit)
    send(page, f"Finish while away {mark}")
    list_screen(visit)
    rows(page, "Other chat").click()
    list_screen(visit)
    expect(page.get_by_text(re.compile("Unread|New answer", re.I)).first).to_be_visible(
        timeout=8_000
    )


def test_e2e_44_search(browse, stack, viewport):
    """ACHAT-E2E-44, CHAT-LIST-2."""
    visit = browse(person(stack, viewport, "l44"))
    seed_chat(visit, "Drawdown in Main")
    seed_chat(visit, "Apple notes")
    page = open_chat(visit)
    list_screen(visit)
    page.get_by_label("Search chats").fill("drawdown")
    expect(rows(page, "Drawdown in Main")).to_be_visible()
    expect(rows(page, "Apple notes")).to_have_count(0)


def test_e2e_45_archive(browse, stack, viewport):
    """ACHAT-E2E-45, CHAT-LIST (archive)."""
    visit = browse(person(stack, viewport, "l45"))
    seed_chat(visit, "Old idea")
    page = open_chat(visit)
    list_screen(visit)
    page.get_by_role("button", name="More for Old idea", exact=True).click()
    page.get_by_role("button", name="Archive", exact=True).click()
    expect(rows(page, "Old idea")).to_have_count(0)
    page.get_by_role("button", name="Archived").click()
    archived = page.locator("#archived-list")
    expect(archived.get_by_text("Old idea")).to_be_visible()
    archived.get_by_role("button", name="Unarchive").click()
    expect(rows(page, "Old idea")).to_be_visible()


def test_e2e_46_delete_and_undo(browse, stack, viewport):
    """ACHAT-E2E-46, CHAT-LIST-3."""
    visit = browse(person(stack, viewport, "l46"))
    seed_chat(visit, "Throwaway")
    page = open_chat(visit)
    list_screen(visit)
    page.get_by_role("button", name="More for Throwaway", exact=True).click()
    page.get_by_role("button", name="Delete", exact=True).click()
    expect(page.get_by_text("Chat deleted.")).to_be_visible()
    page.get_by_role("button", name="Undo").click()
    expect(rows(page, "Throwaway")).to_be_visible()


def test_e2e_47_switching_chats_mid_turn(browse, stack, viewport):
    """ACHAT-E2E-47, CHAT-LIST (running mark), CHAT-STREAM-21."""
    mark = script(stack, viewport, "l47", [paragraphs(30)])
    visit = browse(person(stack, viewport, "l47"))
    seed_chat(visit, "Second chat")
    page = open_chat(visit)
    send(page, f"Keep working {mark}")
    expect(answers(page).last).to_contain_text("Paragraph 1")
    expect(page).to_have_url(re.compile(r"/assistant/cnv_"))
    first_url = page.url
    list_screen(visit)
    expect(page.get_by_text("Answering").first).to_be_visible()
    rows(page, "Second chat").click()
    expect(page).not_to_have_url(first_url)
    expect(status(page)).to_have_count(0)
    expect(answers(page)).to_have_count(0)
    page.goto(first_url)
    wait_idle(page, timeout=60_000)
    expect(answers(page).last).to_contain_text("Paragraph 20")


# ---- accessibility ----------------------------------------------------------------------


def test_e2e_48_polite_announcements_once_each(browse, stack, viewport):
    """ACHAT-E2E-48, CHAT-A11Y-26."""
    mark = script(
        stack,
        viewport,
        "a48",
        [{"think": THINK[:5], "tools": [{"name": "list_portfolios"}]}, {"reply": "auto"}],
    )
    page = open_chat(browse(person(stack, viewport, "a48")))
    record_announcer(page)
    send(page, f"Tell me {mark}")
    wait_idle(page)
    expect(answers(page).last).to_contain_text("holds only cash")
    heard = said(page)
    for line in ("Assistant is answering", "Answer ready"):
        assert heard.count(line) == 1, heard
    assert heard.index("Assistant is answering") < heard.index("Answer ready"), heard
    assert any("portfolio" in h.lower() for h in heard), heard
    assert not any("Weighing point" in h or "tokens" in h for h in heard), heard


def test_e2e_49_keyboard_only_turn(browse, stack, viewport):
    """ACHAT-E2E-49, CHAT-A11Y (keyboard only)."""
    desktop_only(viewport)
    mark = script(
        stack, viewport, "a49", [{"tools": [{"name": "list_portfolios"}]}, {"reply": "auto"}]
    )
    page = open_chat(browse(person(stack, viewport, "a49")))
    page.locator("body").focus()
    for _ in range(80):
        if box(page).evaluate("el => el === document.activeElement"):
            break
        page.keyboard.press("Tab")
    expect(box(page)).to_be_focused()
    page.keyboard.type(f"Keyboard only {mark}")
    page.keyboard.press("Enter")
    wait_idle(page)
    row = tool_rows(page).first
    # Shift+Tab in an empty box changes the mode (spec 5.5), so type first.
    page.keyboard.type("x")
    for _ in range(80):
        if row.evaluate("el => el === document.activeElement"):
            break
        page.keyboard.press("Shift+Tab")
    expect(row).to_be_focused()
    page.keyboard.press("Enter")
    expect(row).to_have_attribute("aria-expanded", "true")


def test_e2e_50_focus_order(browse, stack, viewport):
    """ACHAT-E2E-50, CHAT-KEY-14 (Shift+Tab with text moves focus)."""
    desktop_only(viewport)
    page = open_chat(browse(person(stack, viewport, "a50")))
    field = box(page)
    field.fill("some text")
    pill = page.locator("app-composer-footer button.mode")
    before = pill.inner_text() if pill.count() else ""
    seen: list[str] = []
    for _ in range(12):
        page.keyboard.press("Tab")
        seen.append(
            page.evaluate(
                """() => { const a = document.activeElement;
                  return (a.closest('app-composer') ? 'composer:' : 'page:')
                    + (a.getAttribute('aria-label') || a.textContent || '').trim().slice(0, 40); }"""
            )
        )
        if send_button(page).evaluate("el => el === document.activeElement"):
            break
    assert send_button(page).evaluate("el => el === document.activeElement"), seen
    assert all(s.startswith("composer:") for s in seen), seen
    field.focus()
    field.press("Shift+Tab")
    expect(field).not_to_be_focused()
    if pill.count():
        expect(pill).to_have_text(before)


def test_e2e_51_reduced_motion(browse, stack, viewport):
    """ACHAT-E2E-51, spec 4.9 reduced motion."""
    mark = script(
        stack,
        viewport,
        "a51",
        [
            {"think": THINK, "pause": 0.1, "tools": [{"name": "list_portfolios", "delay": 4}]},
            {"reply": "auto"},
        ],
    )
    visit = browse(person(stack, viewport, "a51"))
    visit.page.emulate_media(reduced_motion="reduce")
    page = open_chat(visit)
    send(page, f"Calm please {mark}")
    running_now = """() => document.getAnimations()
      .filter(a => a.playState === 'running')
      // Reduced motion keeps a 0.01 ms transition (styles/_base.scss): not motion.
      .filter(a => (a.effect?.getComputedTiming().duration ?? 0) > 1)
      .map(a => (a.effect?.target?.className?.baseVal ?? a.effect?.target?.className ?? '')
        + ':' + (a.animationName || a.constructor.name))"""
    expect(page.locator("app-thinking-block p.head")).to_be_visible()
    assert page.evaluate(running_now) == [], "thinking animates under reduced motion"
    expect(tool_rows(page).first).to_have_attribute("data-status", "running", timeout=15_000)
    assert page.evaluate(running_now) == [], "a running tool animates under reduced motion"
    wait_idle(page)


def test_e2e_52_contrast_and_axe(browse, stack, viewport):
    """ACHAT-E2E-52, CHAT-A11Y (axe on live states)."""
    think = script(
        stack,
        viewport,
        "a52",
        [
            {"think": THINK, "pause": 0.2, "tools": [{"name": "list_portfolios", "delay": 6}]},
            paragraphs(40),
        ],
    )
    visit = browse(person(stack, viewport, "a52"))
    page = open_chat(visit)
    send(page, f"Check me {think}")
    expect(page.locator("app-thinking-block p.head")).to_be_visible()
    visit.check_page("achat thinking", live=True)
    expect(tool_rows(page).first).to_have_attribute("data-status", "running", timeout=15_000)
    visit.check_page("achat tool running", live=True)
    expect(answers(page).last).to_contain_text("Paragraph 1", timeout=20_000)
    stop(page)
    expect(ending(page)).to_contain_text("Stopped")
    visit.check_page("achat stopped", live=True)


# ---- phone ------------------------------------------------------------------------------


def test_e2e_53_phone_390(browse, stack, viewport):
    """ACHAT-E2E-53, CHAT-PHONE-1, CHAT-A11Y-3."""
    if viewport != "phone":
        pytest.skip("phone only")
    mark = script(
        stack,
        viewport,
        "p53",
        [{"think": THINK[:15], "tools": [{"name": "list_portfolios", "delay": 2}]}, paragraphs(40)],
    )
    visit = browse(person(stack, viewport, "p53"))
    page = open_chat(visit)
    assert page.viewport_size == {"width": 390, "height": 844}

    def flat() -> None:
        w = page.evaluate(
            "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
        )
        assert w[0] <= w[1], f"sideways scroll {w}"

    def big(locator) -> None:
        b = locator.bounding_box()
        assert b is not None and b["height"] >= 44 and b["width"] >= 44, b

    big(send_button(page))
    send(page, f"On the go {mark}")
    expect(page.locator("app-thinking-block").first).to_be_visible()
    flat()
    big(send_button(page))
    expect(tool_rows(page).first).to_be_visible(timeout=15_000)
    flat()
    expect(answers(page).last).to_contain_text("Paragraph 1", timeout=20_000)
    send_button(page).tap()
    expect(ending(page)).to_contain_text("Stopped")
    flat()
    pill = page.locator("app-composer-footer button.mode")
    if pill.count():
        big(pill)


# ---- permissions ------------------------------------------------------------------------


def test_e2e_54_viewer_is_research_only(browse, stack, viewport):
    """ACHAT-E2E-54, CHAT-SAFE-6."""
    mark = script(stack, viewport, "s54", [ENABLE, {"tools": [ALERT]}, {"reply": "auto"}])
    page = open_chat(browse(person(stack, viewport, "s54", role="viewer")))
    pill = page.locator("app-composer-footer button.mode")
    if pill.count():
        expect(pill).to_contain_text("Research only")
    send(page, f"Alert me on AAA.US {mark}")
    wait_idle(page)
    expect(page.locator("app-confirm-card")).to_have_count(0)
    expect(page.get_by_text(re.compile("Created price alert"))).to_have_count(0)


def test_e2e_55_research_mode_refuses_writes(browse, stack, viewport):
    """ACHAT-E2E-55, CHAT-SAFE (research mode on the server)."""
    mark = script(stack, viewport, "s55", [ENABLE, {"tools": [ALERT]}, {"reply": "auto"}])
    visit = browse(person(stack, viewport, "s55"))
    chat = seed_chat(visit, "Research chat")
    resp = visit.api(
        "PATCH",
        f"/api/assistant/conversations/{chat}",
        data=json.dumps({"mode": "research"}),
        headers={"Content-Type": "application/json"},
    )
    assert resp.ok, resp.text()
    page = open_chat(visit, f"/assistant/{chat}")
    send(page, f"Alert me on AAA.US {mark}")
    wait_idle(page)
    expect(page.locator("app-confirm-card")).to_have_count(0)
    row = page.locator("app-tool-row").filter(has_text="Create a price alert")
    expect(row).to_contain_text(re.compile("research only", re.I))
    expect(row.locator("button.head")).not_to_have_attribute("data-status", "done")


def test_e2e_56_own_data_only(browse, stack, viewport):
    """ACHAT-E2E-56, CHAT-SAFE (own data)."""
    owner = browse(person(stack, viewport, "s56a"))
    chat = seed_chat(owner, "Private plans")
    other = browse(person(stack, viewport, "s56b"))
    other.guard.expect_refusal(404, rf"/api/assistant/conversations/{chat}", "not theirs")
    assert other.api("GET", f"/api/assistant/conversations/{chat}").status == 404
    page = other.go(f"/assistant/{chat}")
    expect(page.get_by_role("alert").first).to_be_visible()
    expect(page.get_by_text("Private plans")).to_have_count(0)


# ---- Greek ------------------------------------------------------------------------------


def greek(visit: Visit) -> None:
    resp = visit.api(
        "PUT",
        "/api/auth/me/language",
        data=json.dumps({"language": "el"}),
        headers={"Content-Type": "application/json"},
    )
    assert resp.ok, resp.text()


def test_e2e_57_live_chat_in_greek(browse, stack, viewport):
    """ACHAT-E2E-57, CHAT-A11Y (i18n), the console copy in Greek."""
    mark = script(stack, viewport, "g57", [{"think": THINK, "pause": 0.1, **paragraphs(60)}])
    visit = browse(person(stack, viewport, "g57"))
    greek(visit)
    page = open_chat(visit)
    expect(page.locator("html")).to_have_attribute("lang", "el")
    expect(page.get_by_role("textbox", name="Μήνυμα στον βοηθό")).to_be_visible()
    record_announcer(page)
    send(page, f"Γεια {mark}")
    expect(page.locator("app-thinking-block p.head")).to_contain_text("Σκέφτεται")
    expect(page.get_by_role("button", name=re.compile("^Σκέφτηκε για"))).to_be_visible(
        timeout=15_000
    )
    expect(answers(page).last).to_contain_text("Paragraph 1")
    stop(page)
    expect(ending(page)).to_contain_text("Σταμάτησε · Τι να κάνει αντί γι' αυτό;")
    assert "Ο βοηθός απαντά" in said(page), said(page)


@pytest.mark.xfail(reason="tool labels come from the server catalog in English")
def test_e2e_58_tool_names_in_greek(browse, stack, viewport):
    """ACHAT-E2E-58."""
    mark = script(
        stack, viewport, "g58", [{"tools": [{"name": "list_portfolios"}]}, {"text": "Εντάξει."}]
    )
    visit = browse(person(stack, viewport, "g58"))
    greek(visit)
    page = open_chat(visit)
    send(page, f"Χαρτοφυλάκιο {mark}")
    wait_idle(page)
    expect(tool_rows(page).first).not_to_contain_text("List your portfolios", timeout=2_000)
