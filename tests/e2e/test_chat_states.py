"""The assistant page's state matrix (CHAT-STATE-8): every state from the
flows shows its own words, on desktop and on a phone. States the stack
cannot reach for real (not set up, model offline, a remote model, a halt)
are served by changing the status view on its way to the page.
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.e2e.test_chat_shell import chat_person, open_assistant, patch_status

pytestmark = pytest.mark.e2e


def test_first_visit_card_then_empty_chat(browse, stack, viewport):
    """CHAT-STATE-3 and CHAT-CONV-7: the one-time card, then the notice once."""
    person = chat_person(stack, viewport, "state-first")
    visit = browse(person)
    page = open_assistant(visit)
    card = page.get_by_role("region", name="How the assistant works")
    expect(card).to_be_visible()
    card.get_by_role("button", name="Got it").click()
    expect(card).to_have_count(0)
    expect(page.get_by_text("Ask about your desk")).to_be_visible()
    expect(page.locator('[data-copy="C-NOTICE-1"]')).to_have_count(1)
    page.reload()
    expect(page.get_by_role("region", name="How the assistant works")).to_have_count(0)


def test_not_set_up(browse, stack, viewport):
    """CHAT-STATE-1: no composer; a trader is told to ask the admin."""
    person = chat_person(stack, viewport, "state-off")
    visit = browse(person)

    def off(s: dict[str, Any]) -> None:
        s["configured"] = False

    patch_status(visit.page, off)
    page = visit.go("/assistant")
    expect(
        page.get_by_role("heading", name="Assistant not set up. Ask your admin.")
    ).to_be_visible()
    expect(page.locator("app-assistant-page textarea")).to_have_count(0)


def test_model_offline_keeps_the_list(browse, stack, viewport):
    """CHAT-FAIL-2: starters wait with a countdown; the list still works."""
    person = chat_person(stack, viewport, "state-model-off")
    visit = browse(person)

    def offline(s: dict[str, Any]) -> None:
        s["reachable"] = False

    patch_status(visit.page, offline)
    page = open_assistant(visit)
    # Said beside the starters and beside Send (CHAT-CONV-22).
    expect(page.get_by_text("The model is offline. Trying again in").first).to_be_visible()
    starter = page.locator(".starter").first
    if starter.count():
        expect(starter).to_be_disabled()


def test_offline_banner(browse, stack, viewport):
    """CHAT-PHONE-17: offline shows C-OFF-1."""
    person = chat_person(stack, viewport, "state-net-off")
    visit = browse(person)
    page = open_assistant(visit)
    visit.context.set_offline(True)
    expect(
        page.get_by_text("Offline. You can read chats; new messages wait for the connection.")
    ).to_be_visible()
    visit.context.set_offline(False)
    expect(page.get_by_text("Offline. You can read chats")).to_have_count(0)
    # A drop of the connection never leaves a sheet dead for the rest of the visit.
    page.keyboard.press("Control+/")
    expect(page.get_by_role("dialog", name="Keyboard shortcuts")).to_be_visible()


def test_remote_model_banner(browse, stack, viewport):
    """CHAT-PRIV-1: chat data leaving the machine is said; only admins accept."""
    person = chat_person(stack, viewport, "state-remote")
    visit = browse(person)

    def remote(s: dict[str, Any]) -> None:
        s["remoteModel"] = {"host": "gpu.example.net", "accepted": False}

    patch_status(visit.page, remote)
    page = open_assistant(visit)
    expect(
        page.get_by_text("Chat data leaves this machine: the model is at gpu.example.net.")
    ).to_be_visible()
    expect(page.get_by_role("button", name="Accept", exact=True)).to_have_count(0)


def test_halt_line(browse, stack, viewport):
    """CHAT-SAFE-7: a halt reads Research only and one line by the message box."""
    person = chat_person(stack, viewport, "state-halt")
    visit = browse(person)

    def halted(s: dict[str, Any]) -> None:
        s["halts"] = [{"scope": "user", "reason": "loss limit", "since": None}]

    patch_status(visit.page, halted)
    page = open_assistant(visit)
    expect(page.locator(".halt-line")).to_contain_text("Trading stopped for your portfolios.")
    expect(
        page.get_by_role("button", name="What the assistant can do: Research only")
    ).to_be_visible()


def test_viewer_is_research_only(browse, stack, viewport):
    """CHAT-SAFE-6: a viewer's envelope reads Research only."""
    person = chat_person(stack, viewport, "state-viewer", role="viewer")
    visit = browse(person)
    page = open_assistant(visit)
    expect(
        page.get_by_role("button", name="What the assistant can do: Research only")
    ).to_be_visible()


def test_assistant_quality_lists_the_checked_models(browse, stack, viewport):
    """CHAT-OBS-8 and CHAT-OBS-9: the shipped result fills the table, which
    scrolls inside the page on a phone, and a part score is not "passed"."""
    visit = browse(chat_person(stack, viewport, "state-quality", role="admin"))

    def checked(s: dict[str, Any]) -> None:
        s["eval"] = {"verified": True, "lastRunAt": "2026-12-29T02:04:58Z", "passRate": 0.8125}

    patch_status(visit.page, checked)
    page = visit.go("/assistant/admin")
    expect(page.get_by_test_id("candidates").locator("tbody tr").first).to_be_visible()
    expect(page.get_by_test_id("model-check")).to_contain_text("Missed some checks")
    visit.check_page("Assistant quality", live=True)
