"""The execution pages at phone width, 360 and 390 px (REQ-EXEC-X-9).

One journey per width, with a trader and a paper book of their own:

- approve one waiting ticket and reject another on Orders, Approvals;
- place a paper order by hand on New order;
- stop trading from the strip and resume.

Every step checks the page has no sideways scroll and passes axe.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, time, timedelta

import pytest
from playwright.sync_api import Page, expect

from stonks.store.state import SqliteState
from tests.e2e.conftest import Visit
from tests.e2e.test_journeys_account import answer_step_up_if_asked
from tests.e2e.test_journeys_money_keys import _follow
from tests.e2e.test_journeys_ux_shell import _portfolio, _tickets, _trader
from tests.e2e.ticker_field import add_tickers, ticker_field

pytestmark = pytest.mark.e2e

WIDTHS = (360, 390)


@pytest.fixture
def viewport() -> str:
    """A phone context (touch on); each journey sets its own width."""
    return "phone"


@pytest.fixture
def lift_halts_after(stack):
    """A failed journey must not leave trading halted for the rest."""
    yield
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        state.execute(
            "UPDATE risk_halts SET cleared_at = ?, cleared_by = 'test:e2e',"
            " clear_reason = 'e2e cleanup' WHERE cleared_at IS NULL",
            [datetime.now(UTC).isoformat()],
        )


def _no_sideways_scroll(page: Page, step: str) -> None:
    widths = page.evaluate(
        "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
    )
    assert widths[0] <= widths[1], f"{step}: scrolls sideways {widths}"


def _approve_and_reject(v: Visit, width: int) -> None:
    page = v.go("/orders/approvals")
    tickets = page.locator("article.ticket")
    expect(tickets).to_have_count(2)
    _no_sideways_scroll(page, "approvals")
    v.check_page(f"approvals-{width}")

    # Approve needs a fresh second factor: give one when the console asks.
    v.guard.expect_refusal(403, r"/api/tickets/approve$", "a stale code asks for a fresh one")
    tickets.first.get_by_role("button", name="Approve", exact=True).click()
    answer_step_up_if_asked(v, v.person, page.locator(".toast", has_text="is approved"))
    expect(tickets).to_have_count(1)

    tickets.first.get_by_role("button", name="Reject", exact=True).click()
    sheet = page.get_by_role("dialog", name=re.compile("^Reject"))
    expect(sheet).to_be_visible()
    _no_sideways_scroll(page, "reject sheet")
    sheet.locator("textarea").fill("Too big on a phone")
    sheet.get_by_role("button", name="Reject", exact=True).click()
    expect(page.locator(".toast", has_text="is rejected")).to_be_visible()
    expect(tickets).to_have_count(0)
    _no_sideways_scroll(page, "approvals done")


def _place_paper_order(v: Visit, width: int) -> None:
    page = v.go("/orders/new")
    expect(page.get_by_role("heading", level=1)).to_have_text("New order")
    add_tickers(ticker_field(page, "Ticker"), ["aaa.us"])
    page.get_by_label("Quantity").fill("2")
    page.get_by_label("Why this trade").fill(f"e2e phone buy {width}")
    _no_sideways_scroll(page, "new order")
    page.get_by_role("button", name="Review order").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Buy 2 AAA.US?")
    expect(dialog).to_contain_text("PAPER")
    _no_sideways_scroll(page, "order ticket")
    v.check_page(f"order-ticket-{width}")
    dialog.get_by_role("button", name="Place order").click()
    expect(page.locator(".result")).to_contain_text("Filled")
    _no_sideways_scroll(page, "order placed")


def _stop_and_resume(v: Visit, width: int) -> None:
    page = v.go("/orders")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    strip = page.locator("app-session-strip .strip")
    page.locator("app-session-strip").get_by_role("button", name="Stop trading").click()
    sheet = page.get_by_role("dialog", name="Stop trading")
    expect(sheet.locator("app-mode-stamp")).to_contain_text("PAPER")
    _no_sideways_scroll(page, "stop sheet")
    v.check_page(f"stop-sheet-{width}")
    sheet.get_by_role("button", name="Stop trading").click()
    expect(strip).to_have_attribute("data-tone", "kill")
    _no_sideways_scroll(page, "trading stopped")
    v.check_page(f"halted-{width}")

    strip.get_by_role("button", name="Resume").click()
    ticket = page.get_by_role("dialog", name="Resume trading?")
    expect(ticket).to_be_visible()
    _no_sideways_scroll(page, "resume sheet")
    ticket.get_by_role("button", name="Resume trading").click()
    expect(strip).to_have_attribute("data-tone", "calm")


@pytest.mark.parametrize("width", WIDTHS)
def test_execution_pages_work_at_phone_width(browse, stack, width, lift_halts_after):
    person = _trader(stack, f"exec-phone-{width}")
    pid = _portfolio(stack, person, f"Phone book {width}")
    # Past midnight UTC it is still the day before in New York, so "Send by"
    # names the weekday there: its longest form, whatever time the test runs.
    tomorrow = datetime.now(UTC).date() + timedelta(days=1)
    closes = datetime.combine(tomorrow, time(1), tzinfo=UTC)
    _tickets(stack, pid, ["AAA.US", "BBB.US"], closes=closes)
    v = browse(person)
    v.page.set_viewport_size({"width": width, "height": 800})
    # A paper follow, so Stop trading shows for this trader (FR-06).
    _follow(v, pid)

    _approve_and_reject(v, width)
    _place_paper_order(v, width)
    _stop_and_resume(v, width)
