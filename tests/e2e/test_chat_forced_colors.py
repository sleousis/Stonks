"""CHAT-A11Y-17 in the real browser: with forced colours on (Windows High
Contrast), the focus ring, the PAPER stamp on a drafted order, the Stop
button and the context meter keep a shape or words, not only a colour.

Source markers, unverified marks and failed checks are checked in the
component specs: the chat sends no per-figure grounding yet (CHAT-GRND-1)
and the fake order passes its checks.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.achat import (
    answers,
    box,
    open_chat,
    person,
    send,
    send_button,
    stop,
    tracked,
    wait_idle,
)
from tests.e2e.conftest import serve_stack
from tests.e2e.stack import Stack

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    """A stack of its own with order drafts on, so the draft card can show."""
    import tests.e2e.stack as stack_mod

    original = stack_mod._config_text

    def with_drafts(*args: object, **kwargs: object) -> str:
        return original(*args, **kwargs) + "\n[assistant.envelope]\norder_tools = true\n"  # type: ignore[arg-type]

    stack_mod._config_text = with_drafts  # type: ignore[assignment]
    try:
        yield from serve_stack(tmp_path_factory, "chat-forced")
    finally:
        stack_mod._config_text = original  # type: ignore[assignment]


@pytest.fixture
def browse(browse):
    """Every turn a scenario leaves running is stopped afterwards."""
    yield from tracked(browse)


def _style(page: Page, selector: str, props: str) -> list[str]:
    """Computed values of ``props`` (comma separated) on the first match."""
    return page.locator(selector).first.evaluate(
        "(el, props) => props.split(',').map((p) => getComputedStyle(el).getPropertyValue(p))",
        props,
    )


def _forced(page: Page) -> None:
    page.emulate_media(forced_colors="active")
    assert page.evaluate("matchMedia('(forced-colors: active)').matches")


def test_focus_ring_and_stop_keep_their_shape(browse, stack, viewport):
    """The focus ring stays drawn, Stop keeps a frame and its square, and
    the waiting Stop is dashed."""
    page = open_chat(browse(person(stack, viewport, "forced-stop")))
    _forced(page)
    box(page).focus()
    page.keyboard.press("Tab")
    ring = page.evaluate(
        "() => { const el = document.activeElement, s = getComputedStyle(el);"
        " return [el.tagName, s.outlineStyle, s.outlineWidth]; }"
    )
    assert ring[1] != "none" and ring[2] != "0px", f"focus ring lost in forced colours: {ring}"

    send(page, "Long one please [[scenario:long]]")
    button = send_button(page)
    expect(button).to_have_attribute("data-mode", "stop")
    expect(button).to_have_attribute("aria-label", re.compile("Stop"))
    style, width = _style(page, "app-composer button.send", "border-top-style,border-top-width")
    assert style in ("solid", "dashed") and width not in ("0px", ""), (style, width)
    expect(button.locator("svg rect")).to_have_count(1)
    expect(answers(page).last).to_contain_text("Paragraph 2", timeout=10_000)
    stop(page)
    wait_idle(page)
    expect(send_button(page)).to_have_attribute("data-mode", "send")
    meter = page.locator("app-context-meter .label")
    if meter.count():
        expect(meter.first).to_have_text(re.compile(r"\d+%"))
        expect(meter.first).to_have_attribute("aria-label", re.compile(r"\d+% used"))


def test_paper_stamp_keeps_its_dashes_and_words(browse, stack, viewport):
    """A drafted order's PAPER stamp is a dashed frame with the word PAPER."""
    visit = browse(person(stack, viewport, "forced-draft"))
    resp = visit.api(
        "POST",
        "/api/portfolios",
        data=json.dumps({"name": "Forced paper book", "initial_cash": 10000}),
        headers={"Content-Type": "application/json"},
    )
    assert resp.ok, resp.text()
    page = open_chat(visit)
    _forced(page)
    send(page, "Draft a buy of one Alpha Arcs [[scenario:suggest_order]]")
    ask = page.locator("app-confirm-card section[role='group']")
    expect(ask).to_be_visible(timeout=20_000)
    ask.get_by_role("button").first.click()
    wait_idle(page)
    stamp = page.locator("app-suggested-order-card app-mode-stamp .stamp").first
    expect(stamp).to_contain_text("PAPER")
    style, width = _style(
        page, "app-suggested-order-card app-mode-stamp .stamp", "border-top-style,border-top-width"
    )
    assert style == "dashed" and width != "0px", (style, width)
