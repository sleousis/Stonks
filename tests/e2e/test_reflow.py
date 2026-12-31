"""Reflow, text size and orientation on the console's main pages
(REQ-UX-PHONE-10, REQ-UX-A11Y-13, REQ-UX-PHONE-12; WCAG 1.4.4, 1.4.10, 1.3.4).

``test_accessibility.py`` already fails on sideways scroll at 320 px and at
200 % zoom. These tests add what that check cannot see:

- nothing is cut off: no box hides part of its text with no way to read it;
- nothing is lost: every control shown at full size is still shown, or one
  press away (a menu, a closed section), at the smaller size;
- a phone turned on its side shows every page without sideways scroll, and a
  sheet open while it turns keeps what the person typed.

A desktop window at 200 % zoom is 640 x 400 CSS px, and 400 % is 320 px wide,
the narrowest phone, so the page is laid out at those sizes.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.e2e import a11y
from tests.e2e.conftest import VIEWPORTS
from tests.e2e.stack import ACTIVE_IDS
from tests.e2e.test_accessibility import REFLOW, _settle

pytestmark = pytest.mark.e2e

#: The pages people use most, one per area, with a form, a table and a chart.
PAGES = (
    "/",
    "/portfolios",
    "/strategies",
    f"/strategies/{ACTIVE_IDS['AAA.US']}",
    "/lab",
    "/data",
    "/orders",
    "/orders/new",
    "/health",
    "/ops/halts",
    "/charts/AAA.US",
    "/screener",
    "/journal",
    "/notifications/settings",
    "/profile",
    "/help",
)

#: Where Greek is checked: phones and 400 % zoom, then tablets and desktops.
GREEK_WIDTHS = {"phone": (320, 375), "desktop": (768, 1280, 1440)}

#: A phone on its side.
LANDSCAPE = {"width": 812, "height": 375}

_TWO_FRAMES = "() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))"


def _resized(page, size: dict[str, int]) -> None:
    page.set_viewport_size(size)
    page.evaluate(_TWO_FRAMES)


def _in_greek(visit) -> None:
    """The console in Greek, whose words run longer."""
    answer = visit.api("PUT", "/api/auth/me/language", data={"language": "el"})
    assert answer.ok, answer.text()
    visit.page.evaluate("localStorage.setItem('stonks.language', 'el')")


def _report(found: dict[str, list[str]]) -> str:
    return "\n".join(f"{where}:\n  " + "\n  ".join(p) for where, p in found.items())


def test_nothing_is_cut_off_or_lost_when_zoomed_or_narrow(browse, stack, viewport):
    """REQ-UX-PHONE-10 (phone, 320 px) and REQ-UX-A11Y-13 (desktop, 200 %)."""
    visit = browse(stack.admin)
    visit.guard.expect_refusal(404, r"/live/account-profile$", "no account profile saved yet")
    zoom, size = REFLOW[viewport]
    found: dict[str, list[str]] = {}
    for path in PAGES:
        page = visit.go(path)
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        _settle(page, path)
        assert a11y.mark_actions(page) > 0, path
        _resized(page, size)
        problems = a11y.clipped_text(page) + a11y.lost_actions(page)
        if problems:
            found[f"{path} {zoom}"] = problems
        _resized(page, VIEWPORTS[viewport])
    assert not found, "reflow problems:\n" + _report(found)


def test_greek_fits_at_every_width(browse, stack, viewport):
    """REQ-UX-PHONE-10: Greek runs longer, so it is what leaves a box or the page first."""
    visit = browse(stack.admin)
    visit.guard.expect_refusal(404, r"/live/account-profile$", "no account profile saved yet")
    _in_greek(visit)
    found: dict[str, list[str]] = {}
    try:
        for path in (*PAGES, "/lab/research", "/universes"):
            page = visit.go(path)
            expect(page.get_by_role("heading", level=1)).to_be_visible()
            _settle(page, path)
            for width in GREEK_WIDTHS[viewport]:
                _resized(page, {"width": width, "height": VIEWPORTS[viewport]["height"]})
                problems = a11y.sideways_scroll(page) + a11y.clipped_text(page)
                if problems:
                    found[f"{path} in Greek at {width} px"] = problems
            _resized(page, VIEWPORTS[viewport])
    finally:
        visit.api("PUT", "/api/auth/me/language", data={"language": "en"})
    assert not found, "Greek does not fit:\n" + _report(found)


def test_a_phone_on_its_side_shows_every_page(browse, stack, viewport):
    """REQ-UX-PHONE-12: landscape works as well as portrait."""
    if viewport != "phone":
        pytest.skip("orientation is a phone's")
    visit = browse(stack.admin)
    visit.guard.expect_refusal(404, r"/live/account-profile$", "no account profile saved yet")
    found: dict[str, list[str]] = {}
    for path in PAGES:
        page = visit.go(path)
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        _settle(page, path)
        a11y.mark_actions(page)
        _resized(page, LANDSCAPE)
        problems = a11y.sideways_scroll(page) + a11y.clipped_text(page) + a11y.lost_actions(page)
        if problems:
            found[f"{path} in landscape"] = problems
        _resized(page, VIEWPORTS[viewport])
    assert not found, "landscape problems:\n" + _report(found)


def test_a_sheet_keeps_its_input_when_the_phone_turns(browse, stack, viewport):
    """REQ-UX-PHONE-12: the Stop trading sheet stays open with its reason."""
    if viewport != "phone":
        pytest.skip("orientation is a phone's")
    visit = browse(stack.admin)
    page = visit.go("/ops/halts")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    page.get_by_role("button", name="Stop trading…").click()
    sheet = page.get_by_role("dialog", name="Stop trading")
    expect(sheet).to_be_visible()
    reason = sheet.locator("#kill-sheet-reason")
    reason.fill("Checking a rotation")
    for size in (LANDSCAPE, VIEWPORTS[viewport], LANDSCAPE):
        _resized(page, size)
        expect(sheet).to_be_visible()
        expect(reason).to_have_value("Checking a rotation")
        assert not a11y.sideways_scroll(page), size
    _resized(page, VIEWPORTS[viewport])
    sheet.get_by_role("button", name="Cancel").click()
    expect(sheet).to_be_hidden()


def test_the_checks_see_cut_text_and_lost_controls(browse, viewport):
    """The measurements catch what they are for, so a pass means something."""
    if viewport != "desktop":
        pytest.skip("one run is enough")
    page = browse().page
    page.set_content(
        """<style>
          .cut { width: 60px; overflow: hidden; white-space: nowrap; }
          .dots { width: 60px; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
          @media (max-width: 700px) { .wide-only { display: none; } }
        </style>
        <p class="cut">A sentence far too long for its box</p>
        <p class="dots" title="Shown in full on hover">Shown in full on hover</p>
        <button class="wide-only">Export</button>
        <button class="wide-only" id="moved">Filter</button>
        <details><summary>More</summary><button>Filter</button></details>"""
    )
    a11y.mark_actions(page)
    _resized(page, {"width": 640, "height": 400})
    assert a11y.clipped_text(page) == ['cut off: p.cut "A sentence far too long for its box"']
    assert a11y.lost_actions(page) == ['action lost: button "Export"']
