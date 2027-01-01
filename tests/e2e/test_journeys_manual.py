"""Journeys for the Phase 20 console screens (roadmap 20.1 to 20.4):

- a trader places an order by hand from the ticket, and sees a refusal,
- a trader approves an order draft,
- a trader makes, switches off and deletes a price alert,
- the Telegram panel in Alert settings says the server has no bot.

Each test runs on desktop and on a 375px phone (the ``viewport`` fixture),
with a fresh trader and a paper portfolio of their own.
"""

from __future__ import annotations

import re
import uuid

import pyotp
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit
from tests.e2e.test_journeys import enrol
from tests.e2e.ticker_field import add_tickers, ticker_field

pytestmark = pytest.mark.e2e


def _trader(browse, stack, tag: str, viewport: str) -> Visit:
    """A new trader, signed in, with one paper portfolio."""
    person = stack.add_person("trader", f"{tag}-{viewport}@e2e.test", f"{tag.title()} Trader")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    v: Visit = browse(person)
    made = v.api(
        "POST", "/api/portfolios", data={"name": f"{tag} {viewport}", "initial_cash": 100_000}
    )
    assert made.status == 201, made.text()
    return v


def test_a_trader_places_an_order_by_hand(browse, stack, viewport):
    v = _trader(browse, stack, "ticket", viewport)
    page = v.page
    v.go("/orders/new")
    # F36: New order is a sub-page of Orders with a back link, not a tab.
    expect(page.get_by_role("heading", level=1)).to_have_text("New order")
    expect(page.get_by_role("link", name=re.compile(r"Orders$")).first).to_be_visible()

    add_tickers(ticker_field(page, "Ticker"), ["aaa.us"])
    page.get_by_label("Quantity").fill("3")
    page.get_by_label("Why this trade").fill("e2e manual buy")
    # PO-08: one Review order step checks the order and opens the ticket.
    page.get_by_role("button", name="Review order").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Buy 3 AAA.US?")
    expect(dialog).to_contain_text("PAPER")
    expect(dialog).to_contain_text("pretend money in your paper portfolio")
    v.check_page("order-ticket")
    dialog.get_by_role("button", name="Place order").click()
    expect(page.locator(".result")).to_contain_text("Filled")
    expect(page.locator(".result")).to_contain_text("AAA.US")

    # The ledger has it as a manual order.
    orders = v.api("GET", "/api/orders?origin=manual").json()["items"]
    assert any(o["ticker"] == "AAA.US" and o["origin"] == "manual" for o in orders)

    # Selling more than the book holds is refused on the ticket, never toasted.
    v.guard.expect_refusal(409, r"/api/orders/manual/preview$", "the order is refused")
    page.get_by_role("radio", name="Sell").click()
    page.get_by_label("Quantity").fill("5000")
    page.get_by_label("Why this trade").fill("too big")
    page.get_by_role("button", name="Review order").click()
    expect(page.locator("app-order-refusal, .failure").first).to_contain_text("Not placed")
    v.check_page("order-ticket-refused")
    v.guard.assert_clean()


def test_a_trader_approves_a_suggested_order(browse, stack, viewport):
    v = _trader(browse, stack, "drafts", viewport)
    page = v.page
    made = v.api(
        "POST",
        "/api/orders/drafts",
        data={
            "ticker": "AAA.US",
            "side": "buy",
            "quantity": 2,
            "reason": "e2e draft",
            "retry_key": f"e2e-{uuid.uuid4().hex[:12]}",
        },
    )
    assert made.status == 201, made.text()

    # F9, F36: the old Drafts address lands on the Approvals view of Orders.
    v.go("/orders/drafts")
    expect(page).to_have_url(re.compile(r"/orders/approvals$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Orders")
    expect(page.get_by_role("link", name=re.compile(r"^Approvals")).first).to_have_attribute(
        "aria-current", "page"
    )
    card = page.locator("app-suggested-orders article.ticket", has_text="e2e draft")
    expect(card).to_contain_text("AAA.US")
    # Flow 2: a draft the trader made in the console names them, not a suggester.
    expect(card).to_contain_text("Added by you")
    expect(card).to_contain_text("Waiting for you")
    v.check_page("approvals-suggested")

    card.get_by_role("button", name="Approve the suggested order for AAA.US").click()
    code_box = page.get_by_role("textbox", name="Code")
    dialog = page.get_by_role("dialog")
    # A fresh sign-in counts as a fresh code; ask again only when it is stale.
    if code_box.is_visible():
        code_box.fill(v.person.code())
        page.get_by_role("button", name="Confirm").click()
    expect(dialog).to_contain_text("Buy 2 AAA.US?")
    dialog.get_by_role("button", name="Approve and place").click()
    expect(page.get_by_text("Nothing waits for you")).to_be_visible()

    page.get_by_role("tab", name="History").click()
    placed = page.locator("app-suggested-orders article.ticket", has_text="e2e draft")
    expect(placed).to_contain_text("Placed")
    v.guard.assert_clean()


def test_a_large_suggested_order_asks_for_its_amount(browse, stack, viewport):
    """REQ-PORT-PRE-14: approving asks for the amount. Stopping there leaves
    the suggestion waiting, typing it places the order."""
    v = _trader(browse, stack, "large-draft", viewport)
    page = v.page
    order = {"ticker": "AAA.US", "side": "buy", "quantity": 1, "reason": "e2e large"}
    for _ in range(5):  # the trader's usual order is one share
        placed = v.api("POST", "/api/orders/manual", data=order)
        assert placed.status == 200, placed.text()
    large = order | {"quantity": 10, "retry_key": f"e2e-{uuid.uuid4().hex[:12]}"}
    made = v.api("POST", "/api/orders/drafts", data=large)
    assert made.status == 201, made.text()
    v.guard.expect_refusal(409, r"/api/orders/drafts/[^/]+/approve$", "the amount is asked for")

    v.go("/orders/approvals")
    card = page.locator("app-suggested-orders article.ticket", has_text="e2e large")
    dialog = page.get_by_role("dialog")

    def approve() -> None:
        card.get_by_role("button", name="Approve the suggested order for AAA.US").click()
        dialog.get_by_role("button", name="Approve and place").click()
        expect(dialog).to_contain_text("times your usual order")

    approve()
    v.check_page("large-suggested-order")
    dialog.get_by_role("button", name="Cancel").click()
    expect(card).to_contain_text("Waiting for you")

    approve()
    place = dialog.get_by_role("button", name="Place this large order")
    expect(place).to_be_disabled()
    amount = re.search(r"Type (\d+) to place it", dialog.inner_text())
    assert amount is not None, dialog.inner_text()
    dialog.get_by_role("textbox").fill(amount.group(1))
    place.click()
    expect(page.get_by_text("Nothing waits for you")).to_be_visible()
    v.guard.assert_clean()


def test_a_trader_keeps_price_alerts(browse, stack, viewport):
    v = _trader(browse, stack, "price-alerts", viewport)
    page = v.page
    v.go("/notifications")
    page.get_by_role("link", name="Price alerts").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Price alerts")
    expect(page.get_by_text("No price alerts yet")).to_be_visible()
    v.check_page("price-alerts-empty")

    add_tickers(ticker_field(page, "Ticker"), ["aaa.us"])
    page.get_by_role("radio", name="Falls below").click()
    page.get_by_label("Price level").fill("5")
    page.get_by_label("Name").fill(f"Dip {viewport}")
    page.get_by_role("button", name="Save alert").click()
    alerts = page.locator("tbody tr", has=page.locator(".alert-cell"))
    row = alerts.filter(has_text=f"Dip {viewport}")
    # The level names the currency AAA.US trades in, never a bare number.
    # A browser set to a European region writes US$.
    expect(row).to_contain_text(re.compile(r"Falls below (US)?\$5\.00"))
    # A new alert fires once by default (REQ-NOTIF-PRICE-8).
    expect(row).to_contain_text("Once")

    # A move alert on a watchlist.
    made = v.api(
        "POST", "/api/watchlists", data={"name": f"Swing {viewport}", "tickers": ["BBB.US"]}
    )
    assert made.status == 201, made.text()
    page.reload()
    page.get_by_role("radio", name="One of my lists").click()
    page.get_by_label("List", exact=True).select_option(label=f"Swing {viewport} (1)")
    page.get_by_role("radio", name="Moves by").click()
    page.get_by_label("Percent move").fill("8")
    page.get_by_label("Over how many days").fill("5")
    page.get_by_role("button", name="Save alert").click()
    swing = alerts.filter(has_text=f"Every ticker in Swing {viewport}")
    expect(swing).to_contain_text("Moves 8% either way in 5 days")
    v.check_page("price-alerts")

    # Off, then deleted.
    row.get_by_role("switch").uncheck()
    expect(row.locator(".alert-cell")).to_have_class(re.compile(r"(^| )off( |$)"))
    # Change and Delete sit in the row's detail.
    row.get_by_role("button", name=f"Details for Dip {viewport}").click()
    page.get_by_role("button", name=f"Delete Dip {viewport}").click()
    expect(alerts.filter(has_text=f"Dip {viewport}")).to_have_count(0)
    # Undo puts it back as it was (REQ-UX-SAFE-9), then it goes for good.
    page.get_by_role("button", name="Undo").click()
    expect(alerts.filter(has_text=f"Dip {viewport}")).to_have_count(1)
    page.get_by_role("button", name=f"Delete Dip {viewport}").click()
    expect(alerts.filter(has_text=f"Dip {viewport}")).to_have_count(0)
    rules = v.api("GET", "/api/price-alerts").json()["items"]
    assert [r["condition"] for r in rules] == ["moves_pct"]
    v.guard.assert_clean()


def test_alert_settings_say_first_what_this_server_cannot_send_on(browse, stack, viewport):
    v = _trader(browse, stack, "telegram", viewport)
    page = v.page
    # Alert settings are their one page (F39, FR-15: Settings has no Alerts tab).
    v.go("/notifications/settings")
    expect(page.get_by_role("heading", level=1)).to_have_text("Alert settings")
    expect(page.get_by_role("heading", name="Where alerts reach you")).to_be_visible()
    # REQ-NOTIF-PREF-16: this stack has no push keys and no Telegram bot. The
    # page says so once, before any control, and offers nothing that cannot work.
    note = page.get_by_test_id("outside-channels")
    expect(note).to_contain_text("An admin can set them up.")
    expect(note).not_to_contain_text("STONKS_")
    first = "el => !!(el.compareDocumentPosition(document.querySelector('main input, main select')) & 4)"
    assert note.evaluate(first)
    expect(page.locator("app-telegram-link")).to_have_count(0)
    expect(page.get_by_role("button", name="Turn on notifications")).to_have_count(0)
    v.check_page("settings-telegram")
    v.guard.assert_clean()
