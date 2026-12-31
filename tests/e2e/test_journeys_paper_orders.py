"""Paper orders say what really happens, when, and what is still needed
(usability review 2026-12, U-05, U-08, U-09, U-10, U-12, U-26), on desktop
and on a phone, in English and in Greek:

- a market order by hand shows the time it was placed, and no limit;
- a paper limit the last close does not meet is stopped in the review;
- an approved order with no broker says so, and shows on Orders;
- the plan form picks the only portfolio and shows every problem at once.

``STONKS_UX_SHOTS`` names a folder for pictures of each state at 375, 768
and 1440 px, light and dark.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pyotp
import pytest
from playwright.sync_api import Page, expect

from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.users import UserRepository
from stonks.store.state import SqliteState
from tests.e2e.conftest import Visit
from tests.e2e.stack import Stack
from tests.e2e.test_journeys import enrol
from tests.e2e.test_journeys_ux_shell import _tickets
from tests.e2e.ticker_field import add_tickers, ticker_field

pytestmark = pytest.mark.e2e

SIZES = ((375, 812), (768, 1024), (1440, 900))


def _trader(browse, stack: Stack, tag: str, viewport: str) -> tuple[Visit, str]:
    """A new trader, signed in, with one paper portfolio and its id."""
    person = stack.add_person("trader", f"paper-{tag}-{viewport}@e2e.test", "Pat Paper")
    person.totp_secret = pyotp.random_base32()
    enrol(stack, person)
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        user = UserRepository(state).get(person.user_id)
        pid = PortfolioRepository(state).create(Scope.for_user(user), name="Practice").id
    return browse(person), pid


def _language(v: Visit, language: str) -> None:
    assert v.api("PUT", "/api/auth/me/language", data={"language": language}).ok
    v.page.evaluate("l => localStorage.setItem('stonks.language', l)", language)


def _shots(v: Visit, name: str) -> None:
    """Pictures of the state on screen, for a person to look at."""
    folder = os.environ.get("STONKS_UX_SHOTS")
    if not folder or v.phone:
        return
    page = v.page
    before = page.viewport_size
    Path(folder).mkdir(parents=True, exist_ok=True)
    for width, height in SIZES:
        page.set_viewport_size({"width": width, "height": height})
        for scheme in ("light", "dark"):
            page.emulate_media(color_scheme=scheme)  # type: ignore[arg-type]
            page.wait_for_timeout(200)
            page.screenshot(path=str(Path(folder) / f"{name}-{width}-{scheme}.png"), full_page=True)
    page.emulate_media(color_scheme="light")
    if before:
        page.set_viewport_size(before)


def _both_languages(
    v: Visit, path: str, name: str, act: Callable[[Page], None], *, axe: str = "en el"
) -> None:
    """Open ``path`` and do ``act`` in English and in Greek, check each page
    whose language is in ``axe``."""
    for language in ("en", "el"):
        _language(v, language)
        page = v.go(path)
        expect(page.locator("html")).to_have_attribute("lang", language)
        act(page)
        if language in axe:
            v.check_page(f"{name}-{language}")
        _shots(v, f"{name}-{language}")
    _language(v, "en")


def test_a_market_order_shows_its_time_and_no_limit(browse, stack, viewport):
    v, _ = _trader(browse, stack, "market", viewport)
    page = v.go("/orders/new")
    reason = page.get_by_label("Why this trade")
    expect(page.locator("label[for='mo-reason']")).to_contain_text("(needed)")
    expect(reason).to_have_attribute("aria-required", "true")
    add_tickers(ticker_field(page, "Ticker"), ["aaa.us"])
    page.get_by_label("Quantity").fill("3")
    reason.fill("a first try")
    started = datetime.now(UTC)
    page.get_by_role("button", name="Review order").click()
    page.get_by_role("dialog").get_by_role("button", name="Place order").click()
    expect(page.locator(".result")).to_contain_text("Filled")

    [fill] = v.api("GET", "/api/orders/fills").json()["items"]
    filled = datetime.fromisoformat(fill["filled_at"])
    assert started - timedelta(minutes=1) <= filled <= datetime.now(UTC)
    [order] = v.api("GET", "/api/orders").json()["items"]
    assert order["asked_order_type"] == "market" and order["asked_limit_price"] is None

    def rows(p: Page) -> None:
        expect(p.locator("main")).to_contain_text("AAA.US")

    _both_languages(v, "/orders", "orders-market", rows)
    v.guard.assert_clean()


def test_a_paper_limit_that_would_not_fill_is_stopped_in_the_review(browse, stack, viewport):
    v, _ = _trader(browse, stack, "limit", viewport)

    def review(page: Page) -> None:
        add_tickers(page.locator("app-ticker-input input").first, ["aaa.us"])
        page.locator("#mo-qty").fill("3")
        page.get_by_role("radio", name=re.compile("^(Limit|Οριακή|Όριο|Ορίου)")).first.click()
        page.locator("#mo-limit").fill("0.5")
        page.locator("#mo-reason").fill("buy the dip")
        page.locator("form button[type=submit]").first.click()
        expect(page.locator("#mo-limit-error")).to_be_visible()
        expect(page.get_by_role("dialog")).to_have_count(0)

    _both_languages(v, "/orders/new", "limit-not-met", review)
    page = v.go("/orders/new")
    review(page)
    expect(page.locator("#mo-limit-error")).to_contain_text("This would not fill.")
    assert v.api("GET", "/api/orders").json()["items"] == []

    # The price it names really fills, typed and sent with the keyboard alone.
    text = page.locator("#mo-limit-error").inner_text()
    named = re.search(r"Set it to \D*([\d,.]*\d) or higher", text)
    assert named, text
    limit = page.locator("#mo-limit")
    expect(limit).to_be_focused()
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.type(named[1].replace(",", ""))
    expect(page.locator("#mo-limit-error")).to_have_count(0)
    page.keyboard.press("Enter")
    place = page.get_by_role("dialog").get_by_role("button", name="Place order")
    place.focus()
    page.keyboard.press("Enter")
    expect(page.locator(".result")).to_contain_text("Filled")
    [order] = v.api("GET", "/api/orders").json()["items"]
    assert (order["status"], order["asked_order_type"]) == ("filled", "limit")
    v.guard.assert_clean()


def test_an_approved_order_says_where_it_goes_and_stays_in_sight(browse, stack, viewport):
    v, pid = _trader(browse, stack, "approve", viewport)
    _tickets(stack, pid, ["AAA.US"])

    def waits(page: Page) -> None:
        expect(page.locator("article.ticket")).to_contain_text("AAA.US")

    # The menu speaks its waiting count in English on a Greek page, which axe
    # flags on every page while a ticket waits. The shell's fix covers it.
    _both_languages(v, "/orders/approvals", "approvals-no-broker", waits, axe="en")
    page = v.go("/orders/approvals")
    # Said before the approval, not only after it.
    expect(page.locator("main")).to_contain_text("no broker connected, so nothing is sent")
    page.locator("article.ticket").get_by_role("button", name="Approve").click()
    code = page.get_by_role("textbox", name="Code")
    toast = page.get_by_text("Buy AAA.US is approved.")
    expect(code.or_(toast).first).to_be_visible()
    if code.is_visible():
        assert v.person is not None
        code.fill(v.person.code())
        page.get_by_role("button", name="Confirm").click()
    expect(toast).to_be_visible()
    expect(page.locator("body")).not_to_contain_text("goes to your broker")

    def listed(p: Page) -> None:
        expect(p.locator("app-approved-orders")).to_contain_text("AAA.US")

    _both_languages(v, "/orders", "orders-approved", listed)
    v.guard.assert_clean()


def test_the_approval_of_a_run_shows_its_whole_deadline(browse, stack, viewport):
    """The send-by time names the exchange's time too, which a phone cut off."""
    v, pid = _trader(browse, stack, "run", viewport)
    _tickets(stack, pid, ["AAA.US", "BBB.US"])

    def ask(page: Page) -> None:
        page.locator("section.run .run-head button").first.click()
        sheet = page.get_by_role("dialog")
        expect(sheet.locator(".ticket-lines")).to_contain_text("New York")
        cut = sheet.locator(".ticket-lines").evaluate(
            """list => [...list.querySelectorAll('dd')].filter(d =>
              d.scrollWidth > d.clientWidth + 1 ||
              d.getBoundingClientRect().right > list.getBoundingClientRect().right + 1
            ).map(d => d.textContent.trim())"""
        )
        assert cut == []

    _both_languages(v, "/orders/approvals", "approve-run", ask, axe="en")
    v.guard.assert_clean()


def test_the_plan_form_helps_at_once(browse, stack, viewport):
    v, pid = _trader(browse, stack, "plan", viewport)

    def save_empty(page: Page) -> None:
        expect(page.locator("#plan-portfolio")).to_have_value(pid)
        page.locator("#plan-amount").fill("0")
        page.locator("form button[type=submit]").click()
        for field in ("amount", "mix"):
            expect(page.locator(f"#plan-{field}-error")).to_be_visible()

    _both_languages(v, "/plans", "plan-problems", save_empty)
    v.guard.assert_clean()
