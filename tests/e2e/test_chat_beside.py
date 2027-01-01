"""The assistant beside a page (CHAT-CONV-13, CHAT-PHONE-16), the first
follow-up chip on Tab (CHAT-KEY-8) and files shared from another app
(CHAT-PHONE-12)."""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.test_chat_shell import chat_person, open_assistant

pytestmark = pytest.mark.e2e

PANEL = "app-assistant-beside-panel"
MESSAGE = "Message the assistant"
CHIP = "app-composer .ref-label"

BOXES = """() => {
  const main = document.querySelector('main').getBoundingClientRect();
  const panel = document.querySelector('app-assistant-beside-panel').getBoundingClientRect();
  const doc = document.documentElement;
  const inner = document.querySelector('app-assistant-beside-panel');
  return {
    mainRight: main.right, panelLeft: panel.left, panelRight: panel.right,
    panelBottom: panel.bottom, width: doc.clientWidth, height: window.innerHeight,
    overflow: doc.scrollWidth - doc.clientWidth,
    inside: inner.scrollWidth - inner.clientWidth,
  };
}"""


def ask(page: Page) -> None:
    page.get_by_role("button", name="Ask the assistant", exact=True).click()


def test_the_assistant_opens_beside_the_page_with_its_item(browse, stack, viewport):
    """CHAT-CONV-13: the item is a removable reference, the page stays in use,
    and the reference follows the page. On a phone the assistant's page opens."""
    visit = browse(chat_person(stack, viewport, "beside"))
    page = visit.go("/charts/AAA.US")
    ask(page)
    if visit.phone:
        expect(page).to_have_url(re.compile(r"/assistant$"))
        expect(page.locator(CHIP)).to_have_text("@AAA.US")
        page.go_back()
        expect(page.get_by_role("heading", level=1)).to_have_text("AAA.US")
        return
    panel = page.locator(PANEL)
    expect(panel.get_by_role("heading", name="Assistant", exact=True)).to_be_visible()
    expect(page).to_have_url(re.compile(r"/charts/AAA\.US"))
    expect(panel.locator(CHIP)).to_have_text("@AAA.US")
    expect(panel.get_by_label(MESSAGE)).to_be_focused()
    # The page next to it still answers, and the reference follows it.
    page.get_by_role("link", name="Watchlists", exact=True).first.click()
    expect(page).to_have_url(re.compile(r"/watchlists"))
    expect(panel).to_be_visible()
    expect(panel.locator(CHIP)).to_have_count(0)
    panel.get_by_label(MESSAGE).fill("hello")
    panel.get_by_role("button", name="Send", exact=True).click()
    expect(panel.locator('article[data-role="assistant"]').first).to_be_visible()
    expect(page).to_have_url(re.compile(r"/watchlists"))
    panel.get_by_role("button", name="Close", exact=True).click()
    expect(panel).to_have_count(0)


@pytest.mark.parametrize(
    ("width", "language"), [(768, "en"), (768, "el"), (1100, "en"), (1440, "en")]
)
def test_the_panel_never_covers_the_page(browse, stack, viewport, width, language):
    """CHAT-PHONE-16: from 768 px the page gives up the room, nothing overlaps."""
    if viewport == "phone":
        pytest.skip("beside a page from 768 px")
    visit = browse(chat_person(stack, viewport, f"beside-{width}-{language}"))
    visit.api(
        "PUT",
        "/api/auth/me/language",
        data=json.dumps({"language": language}),
        headers={"Content-Type": "application/json"},
    )
    visit.page.set_viewport_size({"width": width, "height": 900})
    page = visit.go("/charts/AAA.US")
    page.locator("app-ask-assistant button").click()
    expect(page.locator(PANEL).locator("app-composer textarea.field")).to_be_visible()
    if language == "el":
        expect(
            page.locator(PANEL).get_by_role("heading", name="Βοηθός", exact=True)
        ).to_be_visible()
    page.wait_for_timeout(400)  # the panel slides in
    box = page.evaluate(BOXES)
    assert box["mainRight"] <= box["panelLeft"] + 1, box
    assert abs(box["panelRight"] - box["width"]) <= 1, box
    assert box["panelBottom"] <= box["height"] + 1, box
    assert box["overflow"] <= 0, box
    assert box["inside"] <= 0, box
    composer = page.locator(PANEL).locator("app-composer").bounding_box()
    assert composer is not None and composer["y"] + composer["height"] <= box["height"], composer


def test_a_shared_screenshot_waits_in_a_new_chat(browser, stack, viewport):
    """CHAT-PHONE-12: the phone posts the share, the service worker keeps it and
    the assistant attaches it with its text. Nothing is sent."""
    from tests.e2e.conftest import VIEWPORTS, Guard, Visit

    person = chat_person(stack, viewport, "share-file")
    context = browser.new_context(
        viewport=VIEWPORTS[viewport], base_url=stack.base_url, service_workers="allow"
    )
    try:
        guard = Guard()
        guard.attach(context)
        visit = Visit(stack, context, context.new_page(), guard, viewport)
        visit.sign_in(person)
        page = open_assistant(visit)
        page.evaluate("() => navigator.serviceWorker.ready.then(() => null)")
        page.reload()
        page.wait_for_function("() => !!navigator.serviceWorker.controller")
        page.evaluate("""() => {
          const form = document.createElement('form');
          form.method = 'post';
          form.action = '/share-target';
          form.enctype = 'multipart/form-data';
          const text = document.createElement('input');
          text.name = 'share_text';
          text.value = 'What does this say?';
          const files = document.createElement('input');
          files.type = 'file';
          files.name = 'share_files';
          const kept = new DataTransfer();
          kept.items.add(new File(['ticker,weight\\nAAA.US,20\\n'], 'weights.csv', { type: 'text/csv' }));
          files.files = kept.files;
          form.append(text, files);
          document.body.append(form);
          form.submit();
        }""")
        expect(page).to_have_url(re.compile(r"/assistant$"))
        expect(page.get_by_label(MESSAGE)).to_have_value("What does this say?")
        expect(page.locator("app-attachment-tray")).to_contain_text("weights.csv")
        expect(page.locator("app-transcript article")).to_have_count(0)
        assert page.evaluate("() => caches.has('stonks-share')") is False
    finally:
        context.close()
