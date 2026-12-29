"""Assistant chat accessibility rows in the real browser (CHAT-A11Y-7, 9, 10,
11, 14, 16): axe on the parts of an answer (Thinking, tool cards, code,
tables, source and unverified marks, the confirm card and the draft card),
reflow at 320x568 and at 200% zoom, and the Jump to latest pill never
covering what has focus.
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.achat import (
    answers,
    open_chat,
    person,
    script,
    send,
    settle,
    tool_rows,
    tracked,
    wait_idle,
)
from tests.e2e.conftest import new_axe_violations, record_axe, serve_stack
from tests.e2e.stack import Stack

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    """A stack of its own with order drafts on, so the draft card can show. Its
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
        yield from serve_stack(tmp_path_factory, "chat-a11y")
    finally:
        stack_mod._config_text = original  # type: ignore[assignment]


@pytest.fixture
def browse(browse):
    """Every turn a scenario leaves running is stopped afterwards."""
    yield from tracked(browse)


def _axe(page: Page, name: str, viewport: str) -> None:
    violations = new_axe_violations(page, record_axe(page, name, viewport))
    assert not violations, [
        f"{v['id']} ({v['impact']}): {str(v.get('nodes'))[:400]}" for v in violations
    ]


def _no_sideways_scroll(page: Page, where: str) -> None:
    scroll, client = page.evaluate(
        "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
    )
    assert scroll <= client, f"{where}: the page scrolls sideways ({scroll} in {client})"


def test_answer_parts_pass_axe(browse, stack, viewport):
    """CHAT-A11Y-7, CHAT-A11Y-8, CHAT-A11Y-9: Thinking, tool cards (open and
    shut), code blocks and tables pass axe."""
    page = open_chat(browse(person(stack, viewport, "a11y-parts")))
    send(page, "Read my book [[scenario:interleaved_thinking]]")
    wait_idle(page, timeout=40_000)
    expect(page.locator("app-thinking-block").first).to_be_visible()
    head = tool_rows(page).first
    expect(head).to_have_attribute("aria-expanded", "false")
    head.click()
    expect(head).to_have_attribute("aria-expanded", "true")
    thought = page.locator("app-thinking-block button[aria-expanded]").first
    thought.click()
    expect(thought).to_have_attribute("aria-expanded", "true")
    _axe(page, "assistant thinking and tool cards", viewport)

    send(page, "Show me everything [[scenario:kitchen_sink]]")
    wait_idle(page)
    last = answers(page).last
    expect(last.locator("pre[role='group'][tabindex='0'][aria-label]").first).to_be_attached()
    expect(last.locator(".scroll[role='region'][tabindex='0'][aria-label]").first).to_be_attached()
    _axe(page, "assistant code and tables", viewport)


def test_draft_card_passes_axe(browse, stack, viewport):
    """CHAT-A11Y-7, CHAT-A11Y-16: the suggested order card passes axe and its
    name starts with its stamp."""
    visit = browse(person(stack, viewport, "a11y-draft"))
    resp = visit.api(
        "POST",
        "/api/portfolios",
        data=json.dumps({"name": "A11y paper book", "initial_cash": 10000}),
        headers={"Content-Type": "application/json"},
    )
    assert resp.ok, resp.text()
    page = open_chat(visit)
    send(page, "Draft a buy of one Alpha Arcs [[scenario:suggest_order]]")
    ask = page.locator("app-confirm-card section[role='group']")
    expect(ask).to_be_visible(timeout=20_000)
    _axe(page, "assistant confirm card", viewport)
    ask.get_by_role("button").first.click()
    wait_idle(page)
    card = page.locator("app-suggested-order-card article").first
    expect(card).to_be_visible()
    assert (card.get_attribute("aria-label") or "").startswith("PAPER")
    _axe(page, "assistant draft card", viewport)


def test_figure_marks_are_named_buttons_with_a_glyph(browse, stack, viewport):
    """CHAT-A11Y-14: a figure matched to a tool result gets a source mark and
    a figure that matches nothing an unverified mark. Each is a button named
    by its words with a text glyph as well as colour, a tap shows the words,
    and both pass axe, colour contrast included."""
    visit = browse(person(stack, viewport, "a11y-marks"))
    resp = visit.api(
        "POST",
        "/api/portfolios",
        data=json.dumps({"name": "Marks book", "initial_cash": 12345}),
        headers={"Content-Type": "application/json"},
    )
    assert resp.ok, resp.text()
    mark = script(
        stack,
        viewport,
        "a11y-marks",
        [
            {"tools": [{"name": "list_portfolios"}]},
            {"text": "Marks book started with 12345 in cash. Alpha Arcs rose 7.8% last week."},
        ],
    )
    page = open_chat(visit)
    send(page, f"How is my book? {mark}")
    wait_idle(page)
    last = answers(page).last
    source = last.locator("button.fig-src").first
    flag = last.locator("button.fig-flag").first
    expect(source).to_be_visible(timeout=20_000)
    expect(flag).to_be_visible()
    expect(source).to_have_text("\u2022")
    expect(flag).to_have_text("?")
    source_name = source.get_attribute("aria-label") or ""
    assert source_name.startswith("Source: ") and "Marks book, Cash" in source_name, source_name
    flag_name = flag.get_attribute("aria-label") or ""
    assert flag_name, "the unverified mark has no accessible name"
    flag.click()
    expect(flag).to_have_attribute("aria-expanded", "true")
    expect(last).to_contain_text(flag_name)
    # The source stands beside the figure on a tap (CHAT-GRND-1) ...
    source.click()
    expect(source).to_have_attribute("aria-expanded", "true")
    expect(last).to_contain_text(source_name)
    _axe(page, "assistant figure marks", viewport)
    # ... and "Show data" opens the tool card it came from.
    last.get_by_role("button", name="Show data").click()
    expect(last.locator("app-tool-row button.head").first).to_have_attribute(
        "aria-expanded", "true"
    )


@pytest.mark.parametrize(
    "size",
    [{"width": 320, "height": 568}, {"width": 640, "height": 400}],
    ids=["320x568", "zoom-200"],
)
def test_reflow_with_long_words(browse, stack, viewport, size):
    """CHAT-A11Y-10, CHAT-A11Y-11, CHAT-PHONE-1: at 320x568 and at 200% zoom
    of a 1280x800 window (640x400 CSS px) a chat with a long URL, a code block
    and a table never scrolls the page sideways; messages are dir=auto and
    code is ltr."""
    page = open_chat(browse(person(stack, viewport, f"a11y-reflow-{size['width']}")))
    page.set_viewport_size(size)
    url = "https://example.com/" + "x" * 160
    send(page, f"Look at {url} and AAA.US [[scenario:kitchen_sink]]")
    wait_idle(page)
    expect(page.locator("app-user-message [dir='auto']").last).to_contain_text("example.com")
    expect(answers(page).last.locator("app-markdown.text[dir='auto']").first).to_be_attached()
    expect(answers(page).last.locator("pre[dir='ltr']").first).to_be_attached()
    _no_sideways_scroll(page, f"{size['width']}x{size['height']}")


def test_the_pill_and_composer_never_cover_focus(browse, stack, viewport):
    """CHAT-A11Y-10 (WCAG 2.4.11): the composer sits below the transcript,
    never over it, and an element scrolled into view for focus stops above
    the Jump to latest pill."""
    page = open_chat(browse(person(stack, viewport, "a11y-pill")))
    send(page, "Long one [[scenario:scroll]]")
    expect(answers(page).last).to_contain_text("Paragraph 10", timeout=20_000)
    page.locator("stk-chat-view .scroller").evaluate(
        "el => { el.dispatchEvent(new WheelEvent('wheel', { deltaY: -400, bubbles: true }));"
        " el.scrollTo({ top: 0 }); }"
    )
    pill = page.get_by_role("button", name="Jump to latest")
    expect(pill).to_be_visible(timeout=10_000)
    gaps = page.evaluate(
        """() => {
          const s = document.querySelector('stk-chat-view .scroller');
          const dock = document.querySelector('stk-chat-view .dock');
          const pill = document.querySelector('stk-chat-view .jump');
          const sr = s.getBoundingClientRect();
          return {
            covered: sr.bottom - pill.getBoundingClientRect().top,
            padding: parseFloat(getComputedStyle(s).scrollPaddingBottom) || 0,
            overlap: sr.bottom - dock.getBoundingClientRect().top,
          };
        }"""
    )
    assert gaps["overlap"] <= 1, f"the composer dock overlaps the transcript: {gaps}"
    assert gaps["padding"] >= gaps["covered"], f"focus could land under the pill: {gaps}"
    settle(page)
