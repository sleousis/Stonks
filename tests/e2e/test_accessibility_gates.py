"""The accessibility gates find what they are for: each test plants one defect
on a small page of its own, so a gate that stops looking fails here."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page

from tests.e2e import a11y
from tests.e2e.conftest import _AXE, run_axe

pytestmark = pytest.mark.e2e

GOOD = """<!doctype html><html lang="en"><head><title>t</title><style>
  :root { --up: rgb(0, 90, 40); --down: rgb(160, 0, 0); }
  body { margin: 0; } button, a.b { display: inline-block; min-width: 48px; min-height: 48px; }
  :focus-visible { outline: 2px solid blue; }
</style></head><body><main><h1>Page</h1>%s</main></body></html>"""


@pytest.fixture
def show(page: Page):
    def _show(body: str) -> Page:
        page.set_viewport_size({"width": 400, "height": 400})
        page.set_content(GOOD % body)
        return page

    return _show


def test_axe_runs_the_wcag_22_rules_with_target_size(show):
    """REQ-UX-A11Y-2, REQ-QUAL-A11Y-2."""
    tiny = "min-width:0;min-height:0;width:12px;height:12px;padding:0;border:0"
    page = show(
        f'<button style="{tiny}" aria-label="One"></button>'
        f'<button style="{tiny}" aria-label="Two"></button>'
    )
    assert "target-size" in {v["id"] for v in run_axe(page)}


def test_a_full_size_button_half_under_a_bar_is_not_small(show):
    """The bar goes over the page as it scrolls. The button keeps its size."""
    bar = "position:sticky;top:0;height:60px;background:white;z-index:1"
    page = show(
        f'<div style="{bar}"><button style="width:100%;height:60px">Nav</button></div>'
        '<div style="height:500px"></div><button style="width:200px">Save</button>'
        '<div style="height:900px"></div>'
    )
    top = page.get_by_role("button", name="Save").bounding_box()["y"]
    page.evaluate("(y) => scrollTo(0, y)", top - 20)
    assert "target-size" in {
        v["id"] for v in _AXE.run(page, options=a11y.AXE_OPTIONS).response["violations"]
    }
    scrolled = page.evaluate("scrollY")
    assert "target-size" not in {v["id"] for v in run_axe(page)}
    assert page.evaluate("scrollY") == scrolled


FADE = """(id) => { document.getElementById(id).animate(
    [{ opacity: 0.2 }, { opacity: 0.2, offset: 0.9 }, { opacity: 1 }], { duration: 2500 }); }"""


def test_a_value_caught_mid_flash_is_not_faint(show):
    """A value that changes between the wait and axe flashes from a low
    opacity. Its colour at rest is what counts, and a text that is faint at
    rest is still found, moving or not."""
    page = show('<p id="value">41.2</p><p id="faint" style="color:rgb(190,190,190)">Old</p>')

    def faint() -> list[str]:
        found = [v for v in run_axe(page) if v["id"] == "color-contrast"]
        return [target[0] for v in found for target in v["nodes"]]

    page.evaluate(FADE, "value")
    first = _AXE.run(page, options=a11y.AXE_OPTIONS).response["violations"]
    nodes = [n for v in first if v["id"] == "color-contrast" for n in v["nodes"]]
    assert len(nodes) == 2, "axe itself reads the flash"
    assert faint() == ["#faint"]
    page.evaluate(FADE, "faint")
    assert faint() == ["#faint"]


def test_a_sound_page_passes_every_gate(show):
    page = show(
        '<p>Read <a href="#a">the guide</a> first.</p><button>One</button><button>Two</button>'
        '<input type="date" aria-label="Day" style="min-width:48px;min-height:48px">'
        '<figure><div role="img" aria-label="Value"><svg width="200" height="80"></svg></div>'
        "<p>From $10 to $12.</p></figure>"
        '<span style="color:var(--up)">+1.2%</span><span style="color:var(--down)">2 down</span>'
    )
    assert a11y.small_targets(page, a11y.TOUCH_PX) == []
    assert a11y.silent_charts(page) == []
    assert a11y.colour_only(page) == []
    assert a11y.sideways_scroll(page) == []
    assert a11y.keyboard_walk(page) == []


def test_small_targets(show):
    """REQ-UX-PHONE-4, REQ-QUAL-A11Y-5: both sides count, and so does the press
    area a pseudo-element adds."""
    page = show(
        "<style>.low{min-height:0;height:30px}.thin{min-width:0;width:30px;padding:0}"
        ".pill{position:relative;min-height:0;height:20px}"
        ".pill::before{content:'';position:absolute;inset:-14px 0}</style>"
        '<button class="low">Low</button><button class="thin">T</button>'
        '<p style="padding:40px"><button class="pill">Pill</button></p>'
    )
    found = a11y.small_targets(page, a11y.TOUCH_PX)
    assert len(found) == 2
    assert '"Low"' in found[0]
    assert '"T"' in found[1]


@pytest.mark.parametrize("shift", [0, 0.25, 0.5, 0.75])
def test_a_target_two_pixels_short_is_found_wherever_it_sits(show, shift):
    """REQ-QUAL-A11Y-5: the browser rounds the edges of a layer of its own (a
    table that scrolls) to whole pixels. A probe 1 px inside the smallest size
    hit a 22 px link in the rows that sat on half a pixel, and passed it."""
    page = show(
        f'<div style="height:{400 + shift}px"></div><div style="will-change:transform">'
        '<a href="#a" style="font:12px/18px monospace;padding:4px 0">BTC-USD.CC</a></div>'
        '<div style="height:400px"></div>'
    )
    assert len(a11y.small_targets(page, a11y.MOUSE_PX)) == 1


@pytest.mark.parametrize(("height", "found"), [(48, 0), (22, 1)])
def test_a_link_over_its_whole_row_counts_the_whole_row(show, height, found):
    """The title sits at the top of its row, so the press area is not centred
    on it. What counts is how tall the area is."""
    page = show(
        "<style>.over::after{content:'';position:absolute;inset:0}</style>"
        f'<div style="height:400px"></div><div style="position:relative;height:{height}px">'
        '<a href="#a" class="over" style="font:12px/18px monospace">Scheduler stopped</a></div>'
        '<div style="height:400px"></div>'
    )
    assert len(a11y.small_targets(page, a11y.TOUCH_PX)) == found


def test_sideways_scroll(show):
    """REQ-QUAL-A11Y-10: a box that scrolls inside itself is fine."""
    wide = '<div style="width:900px">wide</div>'
    assert a11y.sideways_scroll(show(f'<div style="overflow-x:auto">{wide}</div>')) == []
    assert a11y.sideways_scroll(show(wide))


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        (
            '<button style="outline:none">A</button><button>B</button>',
            'no visible focus on button "A"',
        ),
        (
            "<button>A</button><button onkeydown=\"if(event.key==='Tab')event.preventDefault()\">B</button>"
            "<button>C</button>",
            'focus is trapped on button "B"',
        ),
        ('<button>A</button><button tabindex="3">B</button>', 'tabindex above 0 on button "B"'),
        (
            '<div style="position:fixed;inset:0;background:white"></div><button>A</button>',
            'focus is hidden on button "A"',
        ),
        (
            "<button onfocus=\"document.querySelector('#c').focus()\">A</button><button>B</button>"
            '<button id="c">C</button>',
            'Tab never reached button "B"',
        ),
    ],
)
def test_keyboard_walk(show, body, problem):
    """REQ-QUAL-A11Y-3."""
    assert problem in a11y.keyboard_walk(show(body))


def test_silent_charts(show):
    """REQ-QUAL-A11Y-4."""
    svg = '<svg width="200" height="80"></svg>'
    assert len(a11y.silent_charts(show(svg))) == 1
    assert (
        "no figures"
        in a11y.silent_charts(show(f'<div role="img" aria-label="Value">{svg}</div>'))[0]
    )
    assert "no figure beside it" in a11y.silent_charts(show(f'<p aria-hidden="true">{svg}</p>'))[0]


def test_colour_only(show):
    """REQ-QUAL-A11Y-4: a currency is not a word."""
    page = show(
        '<b style="color:var(--down)">US$120.00</b><b style="color:var(--down)">-US$120.00</b>'
    )
    assert len(a11y.colour_only(page)) == 1


def test_a_ring_the_page_clears_a_frame_later_still_counts(show):
    """The assistant's box draws its own ring, and has focus when it opens."""
    page = show(
        "<style>#box.on{outline:3px solid blue} #box textarea{outline:none}</style>"
        '<div id="box" class="on"><textarea aria-label="Ask"'
        " onfocus=\"this.parentElement.className = 'on'\""
        " onblur=\"requestAnimationFrame(() => (this.parentElement.className = ''))\""
        "></textarea></div>"
    )
    page.locator("textarea").focus()
    assert a11y.keyboard_walk(page) == []
