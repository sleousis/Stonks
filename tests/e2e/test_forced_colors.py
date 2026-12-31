"""REQ-UX-A11Y-16 in the real browser: with forced colours on (a Windows
contrast theme) the browser drops every fill and author colour. The current
page or step, the chosen tab, option or switch must still differ from its neighbours,
the focus ring must show on them, and the wordmark must be readable.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from tests.e2e import frame
from tests.e2e.stack import ACTIVE_IDS
from tests.e2e.test_accessibility import _settle

pytestmark = pytest.mark.e2e

PAGES = (
    "/",
    "/portfolios",
    "/orders",
    "/orders/new",
    "/orders/approvals",
    "/journal",
    "/journal?tab=calendar",
    "/insights",
    "/insights/risk",
    "/charts/AAA.US",
    "/screener",
    "/calendar",
    "/options",
    "/watchlists",
    "/profile",
    "/notifications/settings",
    "/assistant",
    "/studio",
    "/strategies",
    f"/strategies/{ACTIVE_IDS['AAA.US']}",
    "/going-live",
)


def _forced(page: Page) -> None:
    page.emulate_media(forced_colors="active")
    assert page.evaluate("matchMedia('(forced-colors: active)').matches")


def test_what_is_chosen_never_looks_like_its_neighbour(browse, stack, viewport) -> None:
    v = browse(stack.trader)
    _forced(v.page)
    found: list[str] = []
    compared = 0
    for path in PAGES:
        page = v.go(path)
        expect(page.get_by_role("heading", level=1).first).to_be_visible()
        _settle(page, path)
        n, same = frame.chosen_items(page)
        compared += n
        found += [f"{path}: {s}" for s in same]
    assert not found, "\n".join(found)
    assert compared >= len(PAGES), "the sweep compared too little to mean something"


def test_the_check_finds_a_planted_fault(browse, viewport) -> None:
    page = browse().page
    page.set_content(
        """<style>button { border: 1px solid #888; background: #eee; color: #333 }
          .good[aria-selected=true] { text-decoration: underline } .bad[aria-selected=true] { background: #00f; color: #fff }</style>
        <div role="tablist"><button role="tab" class="good" aria-selected="true">A</button><button role="tab" class="good">B</button></div>
        <div role="tablist"><button role="tab" class="bad" aria-selected="true">C</button><button role="tab" class="bad">D</button></div>"""
    )
    assert frame.chosen_items(page) == (2, [])
    _forced(page)
    compared, same = frame.chosen_items(page)
    assert compared == 2 and len(same) == 1 and '"C" looks as "D"' in same[0], same


def test_the_ring_shows_on_the_chosen_tab_and_the_wordmark_reads(browse, stack, viewport) -> None:
    v = browse(stack.trader)
    _forced(v.page)
    page = v.go("/journal")
    _settle(page, "/journal")
    tab = page.get_by_role("tab", selected=True).first
    tab.focus()
    page.keyboard.press("Shift")
    ring = tab.evaluate(
        "(e) => { const s = getComputedStyle(e); return [s.outlineStyle, s.outlineColor, s.backgroundColor]; }"
    )
    assert ring[0] == "solid" and ring[1] != ring[2], f"the focus ring is lost: {ring}"
    ink, fill = page.evaluate(
        """() => {
          const probe = document.body.appendChild(document.createElement('i'));
          probe.style.color = 'CanvasText';
          const mark = [...document.querySelectorAll('.chrome-brand svg path')].find((p) => p.checkVisibility()
            && getComputedStyle(p).fill !== 'none' && !p.closest('mask'));
          return [getComputedStyle(probe).color, getComputedStyle(mark).fill];
        }"""
    )
    assert fill == ink, f"the brand is drawn in {fill}, the theme's ink is {ink}"
