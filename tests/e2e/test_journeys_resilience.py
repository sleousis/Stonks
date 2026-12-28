"""Journeys of a console that keeps working when something breaks:

- Stonks stops answering: within 10 s one line says so and from when the
  figures are, the page stays, and it recovers on its own (REQ-QUAL-RES-12).
- The network goes for a moment under a half-filled order: the page waits out
  of sight and comes back as it was (REQ-UX-RESIL-1).
- The session ends under a half-filled form: sign-in leads back to the same
  page with the text in place, and nothing was sent (REQ-ACCT-SESS-13).
- A slow action says what it is doing (REQ-UX-PERF-4).
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Route, expect

from tests.e2e.stack import Stack
from tests.e2e.test_journeys_ux_shell import _portfolio, _trader

pytestmark = pytest.mark.e2e

API = "**/api/**"


@pytest.fixture
def viewport() -> str:
    return "phone"


def test_losing_stonks_says_so_and_keeps_the_page(browse, stack: Stack):
    person = _trader(stack, "gone")
    _portfolio(stack, person, "Steady")
    v = browse(person)
    page = v.go("/")
    expect(page.get_by_role("heading", name="My portfolio")).to_be_visible()
    notice = page.locator("[data-notice='lost']")
    expect(notice).to_have_count(0)

    v.context.route(API, lambda route: route.abort("connectionrefused"))
    expect(notice).to_contain_text("Stonks cannot be reached", timeout=10_000)
    expect(notice).to_contain_text("every figure on this page is from before then")
    expect(page.get_by_role("heading", name="My portfolio")).to_be_visible()
    v.check_page("lost-stonks")

    v.context.unroute(API)
    expect(notice).to_have_count(0, timeout=10_000)
    expect(page.get_by_role("heading", name="My portfolio")).to_be_visible()


def test_a_half_filled_order_survives_a_short_loss_of_network(browse, stack: Stack):
    person = _trader(stack, "tunnel")
    _portfolio(stack, person, "Tunnel")
    v = browse(person)
    page = v.go("/orders/new")
    quantity = page.get_by_label("Quantity")
    quantity.fill("7")
    page.get_by_label("Why this trade").fill("half a thought")
    quantity.focus()
    # Low on the screen: the line about old figures pushes it down on return.
    page.evaluate("() => scrollTo(0, 0)")

    v.context.set_offline(True)
    offline = page.get_by_role("heading", name="You're offline")
    expect(offline).to_be_visible()
    # No figure from before, and nothing under the notice to fill or press.
    expect(quantity).to_be_hidden()
    v.check_page("offline-over-a-kept-page")

    v.context.set_offline(False)
    expect(offline).to_have_count(0)
    expect(quantity).to_have_value("7")
    expect(quantity).to_be_focused()
    expect(quantity).to_be_in_viewport(ratio=1)
    expect(page.get_by_label("Why this trade")).to_have_value("half a thought")
    expect(page.locator("[data-notice='stale']")).to_contain_text("kept as you left it")


def test_a_half_filled_form_survives_the_end_of_the_session(browse, stack: Stack):
    person = _trader(stack, "expired")
    _portfolio(stack, person, "Half filled")
    v = browse(person)
    v.guard.expect_refusal(401, r"/api/", "the session ended on purpose")
    page = v.go("/orders/new")
    page.get_by_label("Quantity").fill("7")
    page.get_by_label("Why this trade").fill("half a thought")

    def ended(route: Route) -> None:
        if "/api/health" in route.request.url:
            route.fallback()
            return
        route.fulfill(
            status=401,
            content_type="application/problem+json",
            body='{"title":"Unauthorized","status":401,"code":"not_authenticated"}',
        )

    # The console's next request, a background one here, ends the session.
    v.context.route(API, ended)
    expect(page).to_have_url(re.compile(r"/login\?.*next=%2Forders%2Fnew"), timeout=70_000)
    expect(page.locator("main")).to_contain_text("What you typed was not saved or sent")
    v.context.unroute(API)

    page.get_by_label("Email").fill(person.email)
    page.get_by_label("Password").fill(person.password)
    page.get_by_role("button", name="Sign in").click()
    page.get_by_role("textbox", name="Code").fill(person.code())
    page.get_by_role("button", name="Continue").click()
    expect(page).to_have_url(re.compile(r"/orders/new"))
    expect(page.get_by_label("Quantity")).to_have_value("7")
    expect(page.get_by_label("Why this trade")).to_have_value("half a thought")


def test_a_slow_action_says_what_it_is_doing(browse, stack: Stack):
    person = _trader(stack, "slow")
    _portfolio(stack, person, "Slow")
    v = browse(person)
    page = v.go("/")
    expect(page.get_by_role("heading", name="My portfolio")).to_be_visible()
    held: list[Route] = []
    v.context.route("**/chunk-*.js", lambda route: held.append(route))
    page.locator("app-bottom-nav nav.bottom-nav a.tab", has_text="Orders").click()
    line = page.locator("app-working-line [role='status']")
    expect(line).to_have_text("Working on it: Opening the page")
    v.context.unroute("**/chunk-*.js")
    for route in held:
        route.continue_()
    expect(page.get_by_role("heading", level=1)).to_contain_text("Orders")
    expect(line).to_have_text("")
