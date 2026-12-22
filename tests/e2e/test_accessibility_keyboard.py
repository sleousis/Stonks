"""Every page by keyboard alone (REQ-QUAL-A11Y-3; WCAG 2.1.1, 2.1.2, 2.4.3,
2.4.7, 2.4.11), on the desktop layout, where a keyboard is.

- The walk: Tab from the top of each page to its end. Each control is
  reached, shows its focus, is not under a bar, and never holds focus.
- The journey: a person signs in, moves between pages, opens a menu and
  changes a setting without touching a mouse.

``test_journeys_money_keys.py`` does the same for the money and safety sheets.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.e2e import a11y
from tests.e2e.stack import Stack
from tests.e2e.test_accessibility import (
    ADMIN_PAGES,
    LIVE_PATHS,
    SIGNED_OUT_PAGES,
    _expect_live_settings_refusals,
    _settle,
    _trader_pages,
    report,
)
from tests.e2e.test_journeys_money_keys import _FOCUSED, _tab_to, _tab_to_field

pytestmark = pytest.mark.e2e


@pytest.fixture
def viewport() -> str:
    return "desktop"


def _walk(visit, pages, who: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for path in pages:
        page = visit.go(path)
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        _settle(page, path)
        if path.startswith(LIVE_PATHS):
            # The composer takes focus when the chat opens. Walk after that.
            expect(page.locator("app-assistant-page textarea:focus")).to_be_visible()
        if problems := a11y.keyboard_walk(page):
            found[f"{who} {path}"] = problems
    return found


def test_tab_walks_every_signed_out_page(browse):
    found = _walk(browse(), SIGNED_OUT_PAGES, "signed out")
    assert not found, report(found)


def test_tab_walks_every_admin_page(browse, stack: Stack):
    visit = browse(stack.admin)
    _expect_live_settings_refusals(visit)
    found = _walk(visit, ADMIN_PAGES, "admin")
    assert not found, report(found)


def test_tab_walks_every_trader_page(browse, stack: Stack):
    visit = browse(stack.trader)
    _expect_live_settings_refusals(visit)
    found = _walk(visit, _trader_pages(stack), "trader")
    assert not found, report(found)


def test_a_session_by_keyboard_alone(browse, stack: Stack):
    """Sign in, skip to the content, change page from the menu and the
    palette, zoom a chart, and come back, with no mouse."""
    visit = browse()
    page = visit.go("/login")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    page.get_by_label("Email").focus()
    page.keyboard.type(stack.trader.email)
    page.keyboard.press("Tab")
    page.keyboard.type(stack.trader.password)
    page.keyboard.press("Enter")
    # The new step's heading takes focus, so it is read out. The field is next.
    expect(page.get_by_role("textbox", name="Code")).to_be_visible()
    _tab_to_field(page, "INPUT")
    page.keyboard.type(stack.trader.code())
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1)).to_have_text("Today")

    # The skip link leads past the bars, into the page.
    page.reload()
    expect(page.get_by_role("heading", level=1)).to_have_text("Today")
    if page.evaluate(_FOCUSED) != "Skip to content":
        _tab_to(page, r"^Skip to content$")
    page.keyboard.press("Enter")
    expect(page.locator("#main")).to_be_focused()

    # The workspace menu: Enter opens, Escape gives focus back, Enter on a page opens it.
    button = page.locator("app-workspace-menu button[data-open-nav]")
    button.focus()
    page.keyboard.press("Enter")
    menu = page.locator("#workspace-menu")
    expect(menu).to_be_visible()
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(button).to_be_focused()
    page.keyboard.press("Enter")
    _tab_to(page, r"^Watchlists")
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1)).to_have_text("Watchlists")

    # The palette: type, then Enter.
    page.keyboard.press("Control+K")
    expect(page.locator("dialog[data-palette]").get_by_role("combobox")).to_be_focused()
    page.keyboard.type("Journal")
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1)).to_have_text("Journal")

    # A chart zooms and pans by its buttons (REQ-UX-A11Y-7).
    page = visit.go("/charts/AAA.US")
    buttons = page.get_by_role("group", name="Chart view").first
    expect(buttons.get_by_role("button", name="Zoom in")).to_be_visible()
    earlier = buttons.get_by_role("button", name="Earlier")
    expect(earlier).to_have_attribute("aria-disabled", "true")
    buttons.get_by_role("button", name="Zoom in").focus()
    page.keyboard.press("Enter")
    expect(earlier).not_to_have_attribute("aria-disabled", "true")
    earlier.focus()
    page.keyboard.press("Enter")
    later = buttons.get_by_role("button", name="Later")
    expect(later).not_to_have_attribute("aria-disabled", "true")
    buttons.get_by_role("button", name="Show all").focus()
    page.keyboard.press("Enter")
    expect(earlier).to_have_attribute("aria-disabled", "true")
    expect(later).to_have_attribute("aria-disabled", "true")
