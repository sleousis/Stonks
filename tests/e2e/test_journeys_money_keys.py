"""Money and safety journeys by keyboard alone, on sheets that cannot mislead:

- Stop trading and resume complete by keyboard, with focus kept in the open
  sheet and given back to the control that opened it (REQ-UX-A11Y-11,
  REQ-PORT-UX-11). The open sheets pass the axe check.
- After Stop, the red rail names what stopped (REQ-UX-SAFE-11).
- Approve and reject complete by keyboard (REQ-UX-A11Y-11).
- A ticket rejected elsewhere cannot be approved from a stale screen: the
  answer is "This was not done" and the list is read again (REQ-UX-MONEY-11).
- Offline, the rail says "Halt state unknown" and the Stop trading sheet
  says it needs a connection and names Telegram. A press that fails says
  trading was NOT stopped (REQ-UX-RESIL-2, REQ-PORT-UX-12, REQ-UX-SAFE-10).
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.stack import ACTIVE_IDS, Stack
from tests.e2e.test_journeys_ux_shell import _portfolio, _tickets, _trader
from tests.e2e.ticker_field import chip, ticker_field

pytestmark = pytest.mark.e2e


@pytest.fixture
def viewport() -> str:
    """Keyboard journeys run on the desktop layout, where a keyboard is."""
    return "desktop"


@pytest.fixture
def lift_halts_after(stack):
    """A failed journey must not leave trading halted for the rest."""
    from datetime import UTC, datetime

    from stonks.store.state import SqliteState

    yield
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        state.execute(
            "UPDATE risk_halts SET cleared_at = ?, cleared_by = 'test:e2e',"
            " clear_reason = 'e2e cleanup' WHERE cleared_at IS NULL",
            [datetime.now(UTC).isoformat()],
        )


_FOCUSED = """() => {
  const a = document.activeElement;
  if (!a) return '';
  return (a.getAttribute('aria-label') || a.textContent || '').trim();
}"""
_IN_DIALOG = "() => !!document.activeElement?.closest('dialog[open]')"


def _tab_to(page: Page, pattern: str, limit: int = 80) -> None:
    """Press Tab until the focused control's name matches ``pattern``."""
    wanted = re.compile(pattern)
    seen: list[str] = []
    for _ in range(limit):
        page.keyboard.press("Tab")
        name = page.evaluate(_FOCUSED)
        if wanted.search(name):
            return
        seen.append(name[:40])
    raise AssertionError(f"Tab never reached {pattern!r}: {seen}")


def _tab_to_field(page: Page, tag: str, limit: int = 20) -> None:
    """Press Tab until a field of ``tag`` (TEXTAREA, INPUT) has focus."""
    for _ in range(limit):
        if page.evaluate("() => document.activeElement?.tagName") == tag:
            return
        page.keyboard.press("Tab")
    raise AssertionError(f"Tab never reached a {tag}")


def _tab_to_control(page: Page, target: Locator, limit: int = 80) -> None:
    """Press Tab until ``target`` has focus."""
    for _ in range(limit):
        page.keyboard.press("Tab")
        if target.evaluate("el => el === document.activeElement"):
            return
    raise AssertionError("Tab never reached the control")


def _follow(v, pid: str) -> None:
    """A paper follow, so Stop trading shows for the person (FR-06)."""
    made = v.api(
        "POST",
        "/api/subscriptions",
        data={"strategy_id": ACTIVE_IDS["AAA.US"], "portfolio_id": pid, "mode": "paper"},
    )
    assert made.status == 201, made.text()


def test_stop_and_resume_trading_by_keyboard_alone(browse, stack: Stack, lift_halts_after):
    person = _trader(stack, "keys-stop")
    pid = _portfolio(stack, person, "Keys book")
    v = browse(person)
    _follow(v, pid)
    page = v.go("/")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    strip = page.locator("app-session-strip .strip")

    # Open by keyboard, close with Escape: focus is back on Stop trading.
    _tab_to(page, r"^Stop trading$")
    page.keyboard.press("Enter")
    sheet = page.get_by_role("dialog", name="Stop trading")
    expect(sheet).to_be_visible()
    assert page.evaluate(_IN_DIALOG)
    page.keyboard.press("Escape")
    expect(sheet).to_be_hidden()
    assert page.evaluate(_FOCUSED) == "Stop trading"

    # Open again: Tab and Shift+Tab never leave the sheet.
    page.keyboard.press("Enter")
    expect(sheet).to_be_visible()
    for key in ["Tab"] * 12 + ["Shift+Tab"] * 12:
        page.keyboard.press(key)
        assert page.evaluate(_IN_DIALOG), f"focus left the sheet after {key}"
    v.check_page("kill-sheet-keyboard")

    _tab_to(page, r"^Stop trading$")
    page.keyboard.press("Enter")
    expect(strip).to_have_attribute("data-tone", "kill")
    # The rail names what stopped (REQ-UX-SAFE-11).
    expect(page.get_by_role("region", name="Trading halted")).to_contain_text(
        "Trading stopped for Keys book."
    )

    # Resume by keyboard: the paper ticket starts trading again in one press.
    _tab_to(page, r"^Resume$")
    page.keyboard.press("Enter")
    ticket = page.get_by_role("dialog", name="Resume trading?")
    expect(ticket).to_be_visible()
    assert page.evaluate(_IN_DIALOG)
    v.check_page("resume-sheet-keyboard")
    _tab_to(page, r"^Resume trading$")
    page.keyboard.press("Enter")
    expect(strip).to_have_attribute("data-tone", "calm")
    expect(page.locator(".toast", has_text="Trading resumed.")).to_be_visible()


def test_approve_and_reject_tickets_by_keyboard_alone(browse, stack: Stack):
    person = _trader(stack, "keys-tickets")
    pid = _portfolio(stack, person, "Keys tickets")
    _tickets(stack, pid, ["AAA.US", "BBB.US"])
    v = browse(person)
    page = v.go("/orders/approvals")
    expect(page.locator("article.ticket")).to_have_count(2)

    # Reject the first by keyboard: the sheet takes the reason and sends once.
    _tab_to(page, r"^Reject$")
    page.keyboard.press("Enter")
    sheet = page.get_by_role("dialog", name=re.compile("^Reject"))
    expect(sheet).to_be_visible()
    assert page.evaluate(_IN_DIALOG)
    _tab_to_field(page, "TEXTAREA")
    page.keyboard.type("Too big today")
    _tab_to(page, r"^Reject$")
    page.keyboard.press("Enter")
    expect(page.locator(".toast", has_text="is rejected")).to_be_visible()
    expect(page.locator("article.ticket")).to_have_count(1)

    # Approve the other by keyboard (the code is fresh from sign-in).
    _tab_to(page, r"^Approve$")
    page.keyboard.press("Enter")
    expect(page.locator(".toast", has_text="is approved")).to_be_visible()
    expect(page.locator("article.ticket")).to_have_count(0)

    # History says what became of each, in words (REQ-EXEC-TKT-15).
    page.get_by_role("tab", name=re.compile("History")).click()
    expect(page.get_by_text("Rejected by you: Too big today. Nothing was sent.")).to_be_visible()


def test_a_ticket_decided_elsewhere_is_not_done_from_a_stale_screen(browse, stack: Stack):
    person = _trader(stack, "keys-stale")
    pid = _portfolio(stack, person, "Stale book")
    _tickets(stack, pid, ["AAA.US"])
    v = browse(person)
    v.guard.expect_refusal(409, r"/api/tickets/approve$", "approved after a reject elsewhere")
    page = v.go("/orders/approvals")
    expect(page.locator("article.ticket")).to_have_count(1)

    # Another tab rejects it while this one still shows it.
    waiting = v.api("GET", "/api/tickets").json()["items"]
    ticket = next(t for t in waiting if t["status"] == "awaiting_approval")
    done = v.api("POST", f"/api/tickets/{ticket['id']}/reject", data={"reason": "other tab"})
    assert done.status == 200, done.text()

    page.locator("article.ticket").get_by_role("button", name="Approve").click()
    expect(page.locator(".toast[role='alert']")).to_contain_text("This was not done")
    # The list is read again: nothing waits any more.
    expect(page.locator("article.ticket")).to_have_count(0)


def test_offline_the_rail_says_unknown_and_stop_says_it_needs_a_connection(
    browse, stack: Stack, lift_halts_after
):
    person = _trader(stack, "keys-offline")
    pid = _portfolio(stack, person, "Offline book")
    v = browse(person)
    _follow(v, pid)
    page = v.go("/")
    strip = page.locator("app-session-strip .strip")
    expect(strip).to_have_attribute("data-tone", "calm")
    # The sheet loads once the page is idle; open and close it once so its
    # code is in before the connection drops (no service worker in tests).
    stop = strip.get_by_role("button", name="Stop trading")
    expect(stop).to_be_visible()
    stop.click()
    page.get_by_role("dialog", name="Stop trading").get_by_role("button", name="Cancel").click()
    page.wait_for_load_state("networkidle")

    v.context.set_offline(True)
    try:
        # Never shown as clear: the rail warns, with the last read time.
        chip = strip.locator(".rail-chip.unknown")
        expect(chip).to_contain_text("Halt state unknown")
        expect(strip).to_have_attribute("data-tone", "unknown")
        expect(strip.locator("app-mode-stamp").first).to_contain_text("PAPER")

        stop.click()
        sheet = page.get_by_role("dialog", name="Stop trading")
        expect(sheet).to_contain_text("You are offline. Stop trading needs a connection.")
        expect(sheet).to_contain_text("/kill")
        expect(sheet).to_contain_text("Telegram")

        sheet.get_by_role("button", name="Stop trading").click()
        failed = sheet.locator(".not-stopped[role='alert']")
        expect(failed).to_contain_text("Trading was NOT")
        expect(sheet).to_be_visible()
        expect(sheet.get_by_role("button", name="Try again")).to_be_enabled()
        expect(strip).not_to_have_attribute("data-tone", "kill")
    finally:
        v.context.set_offline(False)
    sheet.get_by_role("button", name="Cancel").click()
    expect(strip).to_have_attribute("data-tone", "calm")


def test_a_manual_order_by_keyboard_alone(browse, stack: Stack):
    person = _trader(stack, "keys-order")
    v = browse(person)
    made = v.api("POST", "/api/portfolios", data={"name": "Keys order", "initial_cash": 100_000})
    assert made.status == 201, made.text()
    page = v.go("/orders/new")
    expect(page.get_by_role("heading", level=1)).to_have_text("New order")

    field = ticker_field(page, "Ticker")
    _tab_to_control(page, field)
    page.keyboard.type("aaa.us,")
    expect(chip(field, "aaa.us")).to_be_visible()
    _tab_to_control(page, page.get_by_label("Quantity"))
    page.keyboard.type("3")
    _tab_to_control(page, page.get_by_label("Why this trade"))
    page.keyboard.type("keyboard order")
    _tab_to(page, r"^Review order$")
    page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name=re.compile("Buy 3 AAA.US"))
    expect(dialog).to_be_visible()
    assert page.evaluate(_IN_DIALOG)
    _tab_to(page, r"^Place order$")
    page.keyboard.press("Enter")
    expect(page.locator(".result")).to_contain_text("Filled")
