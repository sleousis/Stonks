"""CHAT-A11Y-17 in the real browser: with forced colours on (Windows High
Contrast), the focus ring, the PAPER stamp on a drafted order, the Stop
button, the context meter, the source markers and unverified marks of a
grounded answer and a failed check on a suggested order keep a shape or
words, not only a colour.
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
    script,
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


def _paper_book(visit, name: str, *, cash: int = 10000) -> str:
    resp = visit.api(
        "POST",
        "/api/portfolios",
        data=json.dumps({"name": name, "initial_cash": cash}),
        headers={"Content-Type": "application/json"},
    )
    assert resp.ok, resp.text()
    return str(resp.json()["id"])


def test_figure_marks_keep_a_glyph_and_a_line(browse, stack, viewport):
    """A figure a tool returned keeps its source dot, and a figure that
    matches nothing keeps its dotted line and its question mark."""
    visit = browse(person(stack, viewport, "forced-figs"))
    pid = _paper_book(visit, "Forced figures book")
    mark = script(
        stack,
        viewport,
        "forced-figs",
        [
            {"tools": [{"name": "get_portfolio", "args": {"portfolio_id": pid}}], "pause": 0},
            {"text": "You hold 10,000 in cash. You made 3 trades in 17 days.", "pause": 0},
        ],
    )
    page = open_chat(visit)
    _forced(page)
    send(page, f"How is my book? {mark}")
    wait_idle(page)
    answer = answers(page).last
    source = answer.locator(".fig-src").first
    expect(source).to_be_visible(timeout=15_000)
    expect(source).to_have_text("\u2022")
    expect(source).to_have_attribute("aria-label", re.compile(r"\w"))
    flagged = answer.locator(".fig:not(.fig-verified):not(.fig-pending)").first
    expect(flagged).to_be_visible()
    expect(flagged.locator(".fig-flag")).to_have_text("?")
    line = flagged.evaluate(
        "(el) => [getComputedStyle(el).textDecorationLine, getComputedStyle(el).textDecorationStyle]"
    )
    assert line[0] == "underline" and line[1] in ("dotted", "wavy"), line


def test_failed_check_keeps_its_mark_and_edge(browse, stack, viewport):
    """A suggested order that fails a check shows a cross and a solid edge.
    The book cannot pay for one share. A sell of a stock it does not hold
    would never reach a card (CHAT-SAFE-31)."""
    visit = browse(person(stack, viewport, "forced-fail"))
    pid = _paper_book(visit, "Forced failed book", cash=10)
    order = {
        "portfolio_id": pid,
        "ticker": "AAA.US",
        "side": "buy",
        "quantity": 1,
        "reason": "Asked in the chat",
        "retry_key": f"e2e-forced-fail-{viewport}",
    }
    mark = script(
        stack,
        viewport,
        "forced-fail",
        [
            # a suggested order takes only an instrument a search returned (CHAT-SAFE-4)
            {"tools": [{"name": "search_instruments", "args": {"q": "AAA.US"}}], "pause": 0},
            {"tools": [{"name": "draft_order", "args": order}], "pause": 0},
            {"text": "The draft waits for you in Approvals.", "pause": 0},
        ],
    )
    page = open_chat(visit)
    _forced(page)
    send(page, f"Draft a buy of one Alpha Arcs {mark}")
    ask = page.locator("app-confirm-card section[role='group']")
    expect(ask).to_be_visible(timeout=20_000)
    ask.get_by_role("button").first.click()
    wait_idle(page)
    failed = page.locator("app-suggested-order-card .failed").first
    expect(failed).to_be_visible(timeout=15_000)
    expect(failed.locator(".mark")).to_have_text("\u2715")
    expect(failed.locator("[data-failed-check]")).not_to_be_empty()
    style, width = _style(
        page, "app-suggested-order-card .failed", "border-left-style,border-left-width"
    )
    assert style == "solid" and width not in ("0px", ""), (style, width)


def test_paper_stamp_keeps_its_dashes_and_words(browse, stack, viewport):
    """A drafted order's PAPER stamp is a dashed frame with the word PAPER."""
    visit = browse(person(stack, viewport, "forced-draft"))
    _paper_book(visit, "Forced paper book")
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
