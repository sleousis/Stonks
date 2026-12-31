"""ACHAT-E2E-06 to 17: tool rows, confirms and the plan card
(docs/design/assistant-chat-e2e.md). Desktop and a 390 x 844 phone.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.achat import (
    answers,
    desktop_only,
    open_chat,
    person,
    record_announcer,
    said,
    script,
    send,
    status,
    tool_rows,
    tracked,
    wait_idle,
)
from tests.e2e.fake_assistant import DECLINED_ANSWER

pytestmark = pytest.mark.e2e


@pytest.fixture
def browse(browse):
    """Every turn a scenario leaves running is stopped afterwards."""
    yield from tracked(browse)


ALERT_STEPS: list[dict[str, Any]] = [
    # A category turned on in one model call offers its tools from the next.
    {"tools": [{"name": "enable_tool_category", "args": {"category": "alerts"}}]},
    {
        "text": "I will ask you before I add the alert.",
        "tools": [
            {
                "name": "create_price_alert",
                "args": {"ticker": "AAA.US", "condition": "crosses_above", "level": 500},
            }
        ],
    },
    {"reply": "auto"},
]


def row(page: Page, label: str):
    return page.locator("app-tool-row").filter(has_text=label)


def head(page: Page, label: str):
    return row(page, label).locator("button.head")


def confirm_card(page: Page):
    return page.locator("app-confirm-card section[role='group']")


def test_e2e_06_one_tool(browse, stack, viewport):
    """ACHAT-E2E-06, CHAT-TOOL-1, CHAT-TOOL-27."""
    mark = script(
        stack, viewport, "t06", [{"tools": [{"name": "list_portfolios"}]}, {"reply": "auto"}]
    )
    page = open_chat(browse(person(stack, viewport, "t06")))
    send(page, f"My book {mark}")
    wait_idle(page)
    expect(tool_rows(page)).to_have_count(1)
    one = head(page, "List your portfolios")
    expect(one).to_have_attribute("data-status", "done")
    expect(row(page, "List your portfolios").locator("p.result")).to_be_visible()
    color = one.locator(".glyph svg path").evaluate("p => getComputedStyle(p).stroke")
    up = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--up').trim()")
    assert up == "" or up not in color, f"done uses the gain colour {color}"
    expect(one).to_have_attribute("aria-expanded", "false")
    one.click()
    expect(one).to_have_attribute("aria-expanded", "true")
    expect(row(page, "List your portfolios").get_by_text("Arguments")).to_be_visible()
    expect(answers(page).last).to_contain_text("holds only cash")


def test_e2e_07_a_sequence_of_tools(browse, stack, viewport):
    """ACHAT-E2E-07, CHAT-TOOL-1."""
    mark = script(
        stack,
        viewport,
        "t07",
        [
            {"tools": [{"name": "list_portfolios"}]},
            {"tools": [{"name": "list_watchlists"}]},
            {"text": "Both read."},
        ],
    )
    page = open_chat(browse(person(stack, viewport, "t07")))
    send(page, f"Two steps {mark}")
    wait_idle(page)
    expect(tool_rows(page)).to_have_count(2)
    expect(tool_rows(page).nth(0)).to_contain_text("List your portfolios")
    expect(tool_rows(page).nth(1)).to_contain_text("List your watchlists")
    for i in range(2):
        expect(tool_rows(page).nth(i)).to_have_attribute("data-status", "done")
    expect(answers(page).last).to_contain_text("Both read.")


def test_e2e_08_parallel_tools(browse, stack, viewport):
    """ACHAT-E2E-08, CHAT-TOOL (index and total)."""
    mark = script(
        stack,
        viewport,
        "t08",
        [
            {
                "tools": [
                    {"name": "list_portfolios"},
                    {"name": "list_watchlists"},
                    {"name": "list_price_alerts"},
                ]
            },
            {"text": "All three read."},
        ],
    )
    page = open_chat(browse(person(stack, viewport, "t08")))
    send(page, f"At once {mark}")
    wait_idle(page)
    expect(tool_rows(page)).to_have_count(3)
    labels = ["List your portfolios", "List your watchlists", "List your price alerts"]
    for i, label in enumerate(labels):
        expect(tool_rows(page).nth(i)).to_contain_text(label)
        expect(tool_rows(page).nth(i)).to_have_attribute("data-status", "done")


def test_e2e_09_slow_tool_shows_elapsed(browse, stack, viewport):
    """ACHAT-E2E-09, CHAT-TOOL (startedAt), CHAT-PERF-16."""
    mark = script(
        stack,
        viewport,
        "t09",
        [{"tools": [{"name": "list_portfolios", "delay": 5}]}, {"reply": "auto"}],
    )
    page = open_chat(browse(person(stack, viewport, "t09")))
    send(page, f"Slow read {mark}")
    one = head(page, "List your portfolios")
    expect(one).to_have_attribute("data-status", "running")
    expect(row(page, "List your portfolios").locator("p.result")).to_contain_text("Running")
    expect(status(page)).to_contain_text(re.compile("portfolio", re.I))
    clock = one.locator(".dur")
    expect(clock).to_have_text(re.compile(r"\d"))
    first = clock.inner_text()
    expect(clock).not_to_have_text(first, timeout=4_000)
    expect(one).to_have_attribute("data-status", "done", timeout=15_000)
    wait_idle(page)


def test_e2e_10_failing_tool(browse, stack, viewport):
    """ACHAT-E2E-10, CHAT-TOOL (failure), CHAT-A11Y-26."""
    mark = script(
        stack,
        viewport,
        "t10",
        [{"tools": [{"name": "list_portfolios", "fail": "Data store busy"}]}, {"reply": "auto"}],
    )
    page = open_chat(browse(person(stack, viewport, "t10")))
    record_announcer(page)
    send(page, f"Fail please {mark}")
    wait_idle(page)
    one = head(page, "List your portfolios")
    expect(one).to_have_attribute("data-status", "failed")
    expect(row(page, "List your portfolios")).to_contain_text("Data store busy")
    assert "Tool failed: List your portfolios" in said(page), said(page)
    expect(answers(page).last.locator(".text").last).not_to_be_empty()


def _ask_alert(page: Page, mark: str) -> None:
    send(page, f"Alert me when AAA.US is above 500 {mark}")
    expect(confirm_card(page)).to_be_visible(timeout=20_000)


def test_e2e_11_confirm_approve(browse, stack, viewport):
    """ACHAT-E2E-11, CHAT-SAFE (ask before changes), CHAT-TOOL-15."""
    mark = script(stack, viewport, "t11", ALERT_STEPS)
    page = open_chat(browse(person(stack, viewport, "t11")))
    _ask_alert(page, mark)
    card = confirm_card(page)
    expect(card).to_contain_text("Create a price alert?")
    expect(page.get_by_text("Waiting for your confirm").first).to_be_visible()
    card.get_by_role("button", name="Create alert").click()
    expect(head(page, "Create a price alert")).to_have_attribute(
        "data-status", "done", timeout=20_000
    )
    wait_idle(page)
    expect(page.get_by_text(re.compile("Created price alert for AAA.US")).first).to_be_visible()


def test_e2e_12_confirm_decline(browse, stack, viewport):
    """ACHAT-E2E-12, CHAT-SAFE (decline)."""
    mark = script(stack, viewport, "t12", ALERT_STEPS)
    page = open_chat(browse(person(stack, viewport, "t12")))
    _ask_alert(page, mark)
    confirm_card(page).get_by_role("button", name="Cancel").click()
    expect(answers(page).last).to_contain_text(DECLINED_ANSWER, timeout=20_000)
    wait_idle(page)
    expect(page.get_by_text(re.compile("Created price alert"))).to_have_count(0)


@pytest.mark.xfail(reason="confirm-card.ts does not take keys yet (confirmKeys() unused)")
def test_e2e_13_esc_on_a_confirm_card_declines(browse, stack, viewport):
    """ACHAT-E2E-13, CHAT-KEY-12 step 4."""
    desktop_only(viewport)
    mark = script(stack, viewport, "t13", ALERT_STEPS)
    page = open_chat(browse(person(stack, viewport, "t13")))
    _ask_alert(page, mark)
    card = confirm_card(page)
    card.focus()
    page.keyboard.press("Escape")
    expect(answers(page).last).to_contain_text(DECLINED_ANSWER, timeout=5_000)


def test_e2e_14_a_pending_change_is_never_claimed_done(browse, stack, viewport):
    """ACHAT-E2E-14, CHAT-GRND (claims), C-LIVE-8."""
    mark = script(stack, viewport, "t14", ALERT_STEPS)
    page = open_chat(browse(person(stack, viewport, "t14")))
    _ask_alert(page, mark)
    text = answers(page).last.inner_text().lower()
    assert "created" not in text, text
    expect(page.get_by_text(re.compile("Created price alert"))).to_have_count(0)
    expect(head(page, "Create a price alert")).not_to_have_attribute("data-status", "done")
    expect(page.locator("app-outcome-line").filter(has_text="Created")).to_have_count(0)
    confirm_card(page).get_by_role("button", name="Cancel").click()
    wait_idle(page)


@pytest.mark.xfail(reason="the confirm card offers Confirm and Cancel only (no C-CONF-2)")
def test_e2e_15_dont_ask_again_for_this_tool(browse, stack, viewport):
    """ACHAT-E2E-15, CHAT-SAFE (remember a tool, never orders)."""
    mark = script(stack, viewport, "t15", ALERT_STEPS)
    page = open_chat(browse(person(stack, viewport, "t15")))
    _ask_alert(page, mark)
    expect(
        confirm_card(page).get_by_role("button", name=re.compile("don't ask again"))
    ).to_be_visible(timeout=3_000)


def test_e2e_16_plan_card(browse, stack, viewport):
    """ACHAT-E2E-16, the plan card (spec 4.7)."""
    page = open_chat(browse(person(stack, viewport, "t16")))
    send(page, "Plan it [[scenario:plan]]")
    card = page.locator("app-plan-card section.card")
    # A slow runner can first see the card at any step: only its last state is fixed.
    expect(card).to_contain_text(re.compile(r"Plan · [0-2] of 3"), timeout=20_000)
    wait_idle(page, timeout=40_000)
    # The script's last plan leaves "Write the summary" active, so the card stays.
    expect(card).to_contain_text("Plan · 2 of 3")
    expect(card.locator("li[data-status='done']")).to_have_count(2)
    expect(card.locator("li[data-status='active']")).to_contain_text("Write the summary")


def test_e2e_17_same_tool_three_times_folds(browse, stack, viewport):
    """ACHAT-E2E-17, spec 4.5 (C-TOOL-25)."""
    steps: list[dict[str, Any]] = [
        {
            "tools": [
                {"name": "search_instruments", "args": {"q": q}} for q in ("AAA", "BBB", "CCC")
            ]
        },
        {"text": "Searched three."},
    ]
    mark = script(stack, viewport, "t17", steps)
    page = open_chat(browse(person(stack, viewport, "t17")))
    send(page, f"Search three {mark}")
    wait_idle(page)
    run = page.get_by_role("button", name=re.compile("^Search tickers 3 times"))
    expect(run).to_be_visible()
    expect(run).to_have_attribute("aria-expanded", "false")
    run.click()
    expect(answers(page).last.locator("app-tool-row")).to_have_count(3)
