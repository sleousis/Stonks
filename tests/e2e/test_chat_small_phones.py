"""The chat on the two small phones the owner checks on (CHAT-OBS-13):
360 x 640 and 390 x 844, with the scripted fake model.

One journey per size covers a refused attachment, send and stream, a tool
card, Stop, the drafted order's approval ticket and the axe check, with no
sideways scroll at any step. It runs on the drafts-on stack of
:mod:`tests.e2e.test_chat_journeys`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import serve_stack
from tests.e2e.stack import Stack
from tests.e2e.test_chat_journeys import (
    answers,
    box,
    no_sideways_scroll,
    person_for,
    send,
    send_button,
    shot,
    wait_idle,
)

pytestmark = pytest.mark.e2e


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
        yield from serve_stack(tmp_path_factory, "chat-small")
    finally:
        stack_mod._config_text = original  # type: ignore[assignment]


SIZES = [{"width": 360, "height": 640}, {"width": 390, "height": 844}]

#: The first bytes of a Windows program: a NUL byte, so never text.
EXE = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff\x00\x00"


def _inside(page: Page, selector: str, width: int) -> None:
    """Nothing in ``selector`` reaches past the screen's right edge."""
    over = page.locator(selector).last.evaluate(
        """(c, w) => [c, ...c.querySelectorAll('*')].filter((e) => {
             const b = e.getBoundingClientRect();
             return b.width > 0 && !e.closest('.visually-hidden') && b.right > w + 1;
           }).map((e) => e.tagName.toLowerCase() + '.' + [...e.classList].join('.')).slice(0, 8)""",
        width,
    )
    assert over == [], f"{selector} runs past {width}px: {over}"


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s['width']}x{s['height']}")
def test_the_chat_on_a_small_phone(browse, stack, viewport, size):
    """CHAT-OBS-13, CHAT-ATT-9, CHAT-STREAM-4, CHAT-TOOL-1, CHAT-QUEUE-4,
    CHAT-GENUI-1, CHAT-PHONE-1, CHAT-PHONE-3."""
    if viewport != "phone":
        pytest.skip("phone sizes only")
    width = size["width"]
    visit = browse(person_for(stack, viewport, f"small-{width}"))
    made = visit.api(
        "POST",
        "/api/portfolios",
        data=json.dumps({"name": "Small phone book", "initial_cash": 10000}),
        headers={"Content-Type": "application/json"},
    )
    assert made.ok, made.text()
    page = visit.page
    page.set_viewport_size(size)
    page.goto(visit.stack.base_url + "/assistant")
    expect(box(page)).to_be_visible()
    no_sideways_scroll(page)

    # a file the assistant cannot read is refused on its chip, before upload
    page.locator("app-attach-menu input[type=file]").last.set_input_files(
        [{"name": "setup.exe", "mimeType": "application/octet-stream", "buffer": EXE}]
    )
    tray = page.get_by_role("list", name="Attached files")
    expect(tray).to_contain_text("This file type cannot be read")
    _inside(page, "app-attachment-chip", width)
    page.get_by_role("button", name="Remove setup.exe").click()
    expect(page.get_by_text("setup.exe")).to_have_count(0)

    # send, and the answer streams in
    send(page, "Tell me about Alpha Arcs [[scenario:plain]]")
    expect(send_button(page)).to_have_attribute("data-mode", "stop")
    expect(page.locator("app-message-answer [aria-busy='true']")).to_have_count(1)
    wait_idle(page)
    expect(answers(page).last).to_contain_text("Paragraph 5")
    no_sideways_scroll(page)

    # a read tool shows as a card
    send(page, "What is in my portfolio? [[scenario:tool_read]]")
    wait_idle(page)
    row = page.locator("app-tool-row").first
    expect(row).to_contain_text("Read your portfolio")
    _inside(page, "app-tool-row", width)

    # Stop keeps the partial answer
    before = answers(page).count()
    send(page, "Long one please [[scenario:long]]")
    expect(answers(page)).to_have_count(before + 1)
    expect(answers(page).nth(before)).to_contain_text("Paragraph 2", timeout=10_000)
    expect(send_button(page)).to_have_attribute("data-mode", "stop")
    page.wait_for_timeout(450)  # past Stop's 400 ms guard against a double tap
    send_button(page).click()
    expect(page.locator("app-ending-line").last).to_contain_text("Stopped")
    expect(send_button(page)).to_have_attribute("data-mode", "send")
    visit.check_page(f"chat stopped {width}", live=True)

    # a drafted order is an approval ticket, never an order
    send(page, "Draft a buy of one Alpha Arcs [[scenario:suggest_order]]")
    ask = page.locator("app-confirm-card section[role='group']")
    expect(ask).to_be_visible(timeout=20_000)
    _inside(page, "app-confirm-card", width)
    ask.get_by_role("button").first.click()
    wait_idle(page)
    card = page.locator("app-suggested-order-card").first
    expect(card).to_contain_text("PAPER")
    expect(card.get_by_role("button", name=re.compile("Discard"))).to_be_visible()
    review = card.get_by_role("link", name=re.compile("Review in Approvals"))
    if review.count() == 0:
        review = card.get_by_role("button", name=re.compile("Review in Approvals"))
    expect(review).to_be_visible()
    expect(page.get_by_role("button", name=re.compile("^Approve"))).to_have_count(0)
    _inside(page, "app-suggested-order-card", width)
    shot(page, f"small-phone-ticket-{width}", viewport)
    visit.check_page(f"chat ticket {width}", live=True)
