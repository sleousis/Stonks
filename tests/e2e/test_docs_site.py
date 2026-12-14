"""The published docs site (``docs/site``) in a real browser (REQ-API-DOCS-7,
REQ-API-DOCS-10): no sideways page scroll on a 360 px phone, wide tables and
commands that scroll in their own box, no axe violation in light or dark, and
every link reachable by keyboard.

The site is served from loopback as the Docs workflow assembles it. The
Swagger UI and ReDoc viewers come from a CDN, which the test blocks, so for
those two pages it checks our own frame around them. ``reference.html`` is
the accessible version of the same contract.
"""

from __future__ import annotations

import functools
import http.server
import shutil
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from tests.e2e.conftest import run_axe

pytestmark = pytest.mark.e2e

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "docs" / "site"
OWN_PAGES = ("index.html", "reference.html", "examples.html", "mcp.html", "accessibility.html")
VIEWERS = ("rest.html", "redoc.html")
PHONE = {"width": 360, "height": 740}
DESKTOP = {"width": 1280, "height": 800}


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    folder = tmp_path_factory.mktemp("site")
    for source in (
        *SITE.iterdir(),
        ROOT / "web" / "openapi.json",
        ROOT / "docs" / "api" / "mcp-tools.json",
    ):
        shutil.copy(source, folder)
    handler = functools.partial(_Quiet, directory=str(folder))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def visit(browser: Browser, site: str) -> Iterator:
    contexts = []

    def go(name: str, size: dict[str, int] = PHONE, scheme: str = "light") -> Page:
        context = browser.new_context(viewport=size, color_scheme=scheme)
        contexts.append(context)
        context.route("https://**", lambda route: route.abort())
        page = context.new_page()
        page.goto(f"{site}/{name}")
        page.wait_for_load_state("networkidle")
        return page

    yield go
    for context in contexts:
        context.close()


def _assert_no_sideways_scroll(page: Page, name: str) -> None:
    scroll, client = page.evaluate(
        "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
    )
    assert scroll <= client, f"{name} scrolls sideways: {scroll} > {client}"


def _open_wide_routes(page: Page) -> None:
    """Open routes with many fields, the widest tables of the reference."""
    page.get_by_label("Filter routes").fill("/api/orders/manual")
    for route in page.locator(".route:visible > summary").all():
        route.click()
    expect(page.locator(".route .table-wrap:visible").first).to_be_visible()


def test_the_list_of_pages_is_complete():
    assert {p.name for p in SITE.glob("*.html")} == {*OWN_PAGES, *VIEWERS}


@pytest.mark.parametrize("name", [*OWN_PAGES, *VIEWERS])
def test_a_page_fits_a_360_px_phone(visit, name):
    page = visit(name)
    expect(page.get_by_role("navigation" if name != "index.html" else "main")).to_be_visible()
    if name == "reference.html":
        _open_wide_routes(page)
    _assert_no_sideways_scroll(page, name)


@pytest.mark.parametrize("name", ["reference.html", "examples.html", "mcp.html"])
def test_wide_content_scrolls_in_its_own_box(visit, name):
    page = visit(name)
    if name == "reference.html":
        _open_wide_routes(page)
    boxes = page.evaluate(
        """() => [...document.querySelectorAll('.table-wrap, pre')]
            .filter(b => b.scrollWidth > b.clientWidth)
            .map(b => [getComputedStyle(b).overflowX, b.tabIndex])"""
    )
    assert boxes, "no wide box on the page, so the check proves nothing"
    assert all(box == ["auto", 0] for box in boxes)


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("size", [PHONE, DESKTOP], ids=["phone", "desktop"])
@pytest.mark.parametrize("name", OWN_PAGES)
def test_our_pages_have_no_axe_violation(visit, name, size, scheme):
    page = visit(name, size, scheme)
    expect(page.get_by_role("heading", level=1)).to_have_count(1)
    if name == "reference.html":
        _open_wide_routes(page)
    assert not run_axe(page)


@pytest.mark.parametrize("name", [*(n for n in OWN_PAGES if n != "index.html"), *VIEWERS])
def test_the_keyboard_reaches_the_skip_link_then_the_navigation(visit, name):
    page = visit(name)
    page.keyboard.press("Tab")
    skip = page.get_by_role("link", name="Skip to content")
    expect(skip).to_be_focused()
    expect(skip).to_be_in_viewport()
    for link in page.get_by_role("navigation").get_by_role("link").all():
        page.keyboard.press("Tab")
        expect(link).to_be_focused()


def test_the_viewers_link_to_the_accessible_reference(visit):
    for name in VIEWERS:
        link = visit(name).get_by_role("link", name="Accessible REST reference")
        assert link.get_attribute("href") == "reference.html"


def test_a_route_opens_by_keyboard_and_shows_its_fields(visit):
    page = visit("reference.html")
    page.get_by_label("Filter routes").fill("/api/pnl")
    summary = page.locator(".route:visible > summary").first
    summary.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("group", name="Parameters")).to_be_visible()
