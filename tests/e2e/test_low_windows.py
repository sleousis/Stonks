"""A window under 500 px tall: a phone on its side, or a page at 200 % zoom
(REQ-UX-SHELL-16, REQ-UX-SHELL-17).

- The account menu fits between the two bars and scrolls inside itself, so
  the language choice and everything under it can be reached.
- Once the page scrolls, only the slim bar and the bottom bar stay, and at
  least 70 % of the window is left to read.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.e2e import a11y

pytestmark = pytest.mark.e2e

#: 1280 x 900 at 200 % zoom, the size the finding was measured at.
LOW = {"width": 640, "height": 450}

_BOX = "e => { const r = e.getBoundingClientRect(); return {top: r.top, bottom: r.bottom}; }"

_SIDES = "e => { const r = e.getBoundingClientRect(); return {left: r.left, right: r.right}; }"

#: What is pinned over the page at its middle: the height left between bars.
_FREE = """() => {
  const x = innerWidth / 2;
  const main = document.querySelector('main');
  let free = 0;
  for (let y = 1; y < innerHeight; y += 2) {
    const el = document.elementFromPoint(x, y);
    if (el && (main.contains(el) || el.contains(main))) free += 2;
  }
  return free / innerHeight;
}"""


def _low(page) -> None:
    page.set_viewport_size(LOW)
    page.evaluate("() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")


def test_the_account_menu_scrolls_to_the_language(browse, stack, viewport):
    v = browse(stack.trader)
    page = v.go("/")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    _low(page)
    page.locator("button[data-account-button]").click()
    menu = page.locator("app-account-menu .chrome-sheet")
    expect(menu).to_be_visible()
    box = menu.evaluate(_BOX)
    nav = page.locator("nav.bottom-nav").evaluate(_BOX)
    assert box["top"] >= 0 and box["bottom"] <= nav["top"] + 1, (box, nav)

    before = page.evaluate("scrollY")
    menu.hover()
    page.mouse.wheel(0, 2000)
    page.wait_for_timeout(200)
    assert page.evaluate("scrollY") == before, "the page moved behind the menu"
    greek = menu.get_by_text("Ελληνικά")
    where = greek.evaluate(_BOX)
    assert where["top"] >= box["top"] and where["bottom"] <= box["bottom"] + 1
    try:
        with page.expect_response(
            lambda r: r.url.endswith("/api/auth/me/language") and r.request.method == "PUT"
        ):
            greek.click()
        expect(page.locator("html")).to_have_attribute("lang", "el")
    finally:  # the choice is kept on the shared trader's account
        with page.expect_response(
            lambda r: r.url.endswith("/api/auth/me/language") and r.request.method == "PUT"
        ) as saved:
            menu.get_by_text("English", exact=True).click()
        assert saved.value.ok
    expect(page.locator("html")).to_have_attribute("lang", "en")
    v.guard.assert_clean()


def test_the_page_keeps_most_of_a_low_window(browse, stack, viewport):
    v = browse(stack.trader)
    page = v.go("/")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    _low(page)
    page.mouse.move(LOW["width"] / 2, LOW["height"] / 2)
    page.evaluate("scrollTo(0, 600)")
    page.wait_for_timeout(200)
    assert page.evaluate(_FREE) >= 0.7
    v.guard.assert_clean()


def test_the_greek_rail_fits_a_tablet_with_the_scheduler_stopped(browse, stack, viewport):
    """The admin's scheduler chip gives way first: the portfolio's name and
    Stop keep their room, and the page never scrolls sideways."""
    if viewport != "desktop":
        pytest.skip("one run is enough")
    v = browse(stack.admin)
    page = v.go("/")
    try:
        assert v.api("PUT", "/api/auth/me/language", data={"language": "el"}).ok
        page.set_viewport_size({"width": 768, "height": 900})
        v.go("/orders")
        expect(page.locator("html")).to_have_attribute("lang", "el")
        expect(page.locator(".rail-chip.stopped")).to_be_visible()
        assert not a11y.sideways_scroll(page)
        pick = page.locator("app-session-strip .pick").evaluate(_SIDES)
        chip = page.locator("app-session-strip .rail-chip.phase").first
        assert pick["right"] - pick["left"] > 100
        assert chip.evaluate(_SIDES)["left"] >= pick["right"] - 1
    finally:
        v.api("PUT", "/api/auth/me/language", data={"language": "en"})
