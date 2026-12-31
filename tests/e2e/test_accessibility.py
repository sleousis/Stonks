"""The accessibility gates on every page of the console, on desktop and on a
phone (WCAG 2.2 AA, :mod:`tests.e2e.a11y`):

- axe-core with the 2.2 rules, target size included;
- every control is at least 44 x 44 px on a phone and 24 px elsewhere;
- no sideways scroll at phone width, at 320 px and at 200 % zoom;
- every chart has its key figures in text;
- no gain or loss is told by colour alone.

``test_accessibility_keyboard.py`` walks the same pages by keyboard.

One test per viewport signs in once and visits every route, so a failure
lists all pages with violations at once. The journeys also record axe
results for the states they reach (dialogs, results) in
``test-results/axe-report.json``.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.e2e import a11y
from tests.e2e.conftest import KNOWN_AXE, VIEWPORTS, new_axe_violations, record_axe
from tests.e2e.stack import ACTIVE_IDS, Stack

pytestmark = pytest.mark.e2e

ADMIN_PAGES = (
    "/",
    "/profile",
    "/portfolios",
    "/data/backfill",
    "/data/filing-review",
    "/insights",
    "/insights/risk",
    "/insights/together",
    "/lab/ledger",
    "/admin/users",
    "/admin/audit",
    "/strategies",
    "/strategies?view=ranked",
    "/strategies?view=on-trial",
    "/strategies?view=review",
    "/strategies/models",
    f"/strategies/{ACTIVE_IDS['AAA.US']}",
    "/studio",
    "/lab",
    "/data",
    "/orders",
    "/orders/approvals",
    "/orders/fills",
    "/orders/ticks",
    "/orders/rebalance",
    "/health",
    "/health/service-levels",
    "/ops/settings",
    "/ops/halts",
    "/ops/halts/all",
    "/ops/schedule",
    "/ops/logs",
    "/ops/data-quality",
    "/universes",
    "/welcome",
    "/watchlists",
    "/charts/AAA.US",
    f"/strategies/{ACTIVE_IDS['AAA.US']}/tearsheet",
    # Phase 19 and 20, and 22.6
    "/assistant",
    "/assistant/tasks",
    "/insights/cash-flows",
    "/insights/report",
    "/insights/history",
    "/insights/behaviour",
    "/insights/tax",
    "/going-live?portfolio=pf_default",
    # What folds under the steps is swept open too (U-15).
    "/going-live?portfolio=pf_default#limits",
    "/orders/new",
    "/going-live",
    "/connections",
    "/connections/import",
    "/journal?tab=calendar",
    "/journal?tab=results",
    "/journal?tab=playbooks",
    "/journal?tab=costs",
    "/notifications/price-alerts",
    "/notifications/settings",
    "/live",
    "/options",
    f"/strategies/{ACTIVE_IDS['AAA.US']}?tab=versions",
    # merged since: calendars, the screener, factors and the research loop
    "/calendar",
    "/screener",
    "/lab/factors",
    "/lab/factors/bench",
    "/lab/rankings",
    "/lab/rankings/new",
    "/lab/research",
    # Phase 23
    "/journal",
    # Jobs and the lab's job pages (REQ-API-MOB-6)
    "/ops/jobs",
    "/lab/sweeps",
    "/lab/signal-ic",
    "/whats-new",
    "/help",
    "/demo",
)
#: What anyone can open before signing in.
SIGNED_OUT_PAGES = ("/login", "/landing", "/signup", "/password", "/legal")
TRADER_PAGES = (
    "/",
    "/insights",
    "/insights/risk",
    "/insights/together",
    "/profile",
    "/portfolios",
    "/strategies",
    "/strategies?view=ranked",
    "/strategies?view=on-trial",
    "/welcome",
    "/watchlists",
    "/charts/AAA.US",
    "/assistant",
    "/insights/cash-flows",
    "/insights/tax",
    "/orders/approvals",
    "/orders/new",
    "/going-live",
    "/notifications/price-alerts",
    "/notifications/settings",
    "/calendar",
    "/screener",
    "/journal",
    "/ops/jobs",
)
#: Every page a viewer can open (REQ-UX-ROLE-6): the routes with no admin
#: guard. Pages for doing what a viewer may not (the lab, Build, Stop and
#: resume) stay out of the navigation and are not listed.
VIEWER_PAGES = (
    "/",
    "/profile",
    "/portfolios",
    "/insights",
    "/insights/risk",
    "/insights/together",
    "/insights/cash-flows",
    "/insights/report",
    "/insights/tax",
    "/insights/behaviour",
    "/insights/history",
    "/strategies",
    "/strategies?view=ranked",
    "/strategies?view=on-trial",
    f"/strategies/{ACTIVE_IDS['AAA.US']}",
    f"/strategies/{ACTIVE_IDS['AAA.US']}/tearsheet",
    "/welcome",
    "/watchlists",
    "/charts/AAA.US",
    "/calendar",
    "/screener",
    "/journal",
    "/orders",
    "/orders/approvals",
    "/orders/new",
    "/orders/fills",
    "/going-live",
    "/notifications/price-alerts",
    "/notifications/settings",
    "/ops/jobs",
    "/help",
)


def _trader_pages(stack: Stack) -> tuple[str, ...]:
    """The trader's pages, with Going live for their own portfolio (F3), and
    each fold of it open (U-15)."""
    book = f"/going-live?portfolio={stack.trader_portfolio}"
    return (*TRADER_PAGES, book, f"{book}#stage", f"{book}#record", f"{book}#limits")


def _expect_live_settings_refusals(visit) -> None:
    """Going live reads the account profile, which is 404 until saved."""
    visit.guard.expect_refusal(404, r"/live/account-profile$", "no account profile saved yet")


# Pages that hold an event stream open (the assistant follows the model slot's
# events, CHAT-MODEL-2), so they never go network idle. The tasks page under it
# is a plain page with no composer.
def is_live(path: str) -> bool:
    return path.startswith("/assistant") and path != "/assistant/tasks"


def _settle(page, path: str) -> None:
    page.wait_for_load_state("load" if is_live(path) else "networkidle")


#: What each viewport stands for when a page is zoomed. A 1280 x 800 window at
#: 200 % is 640 x 400 CSS px, and at 400 % it is 320 px wide, as the
#: narrowest phone is (WCAG 1.4.4, 1.4.10).
REFLOW = {
    "desktop": ("at 200 % zoom", {"width": 640, "height": 400}),
    "phone": ("at 320 px", {"width": 320, "height": 640}),
}
# The page has laid out again at its new size.
_TWO_FRAMES = "() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))"


def page_problems(visit, name: str) -> list[str]:
    """Every gate on the page that is open."""
    page = visit.page
    violations = new_axe_violations(page, record_axe(page, name, visit.viewport))
    problems = [f"{v['id']} ({v['impact']}) {v['nodes']}" for v in violations]
    problems += a11y.small_targets(page, a11y.TOUCH_PX if visit.phone else a11y.MOUSE_PX)
    problems += a11y.silent_charts(page)
    problems += a11y.colour_only(page)
    problems += a11y.sideways_scroll(page)
    zoom, size = REFLOW[visit.viewport]
    page.set_viewport_size(size)
    page.evaluate(_TWO_FRAMES)
    problems += [f"{zoom}: {found}" for found in a11y.sideways_scroll(page)]
    page.set_viewport_size(VIEWPORTS[visit.viewport])
    return problems


def _audit(visit, pages, who: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for path in pages:
        page = visit.go(path)
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        _settle(page, path)
        if problems := page_problems(visit, f"{who} {path}"):
            found[f"{who} {path}"] = problems
    return found


def report(found: dict[str, list[str]]) -> str:
    return "accessibility problems:\n" + "\n".join(
        f"{where}:\n  " + "\n  ".join(problems) for where, problems in found.items()
    )


def test_every_signed_out_page_is_accessible(browse, viewport):
    found = _audit(browse(), SIGNED_OUT_PAGES, "signed out")
    assert not found, report(found)


def test_every_page_is_accessible(browse, stack, viewport):
    found: dict[str, list[str]] = {}
    admin = browse(stack.admin)
    _expect_live_settings_refusals(admin)
    found |= _audit(admin, ADMIN_PAGES, "admin")
    trader = browse(stack.trader)
    _expect_live_settings_refusals(trader)
    found |= _audit(trader, _trader_pages(stack), "trader")
    assert not found, report(found)


def test_a_ticker_link_in_a_table_is_a_full_target(browse, stack, viewport):
    """REQ-UX-PHONE-4: the box itself is 24 px tall for a mouse and 44 px for
    a finger, on a phone, a tablet and a wide screen."""
    page = browse(stack.admin).go("/data")
    links = page.locator("app-coverage-panel a.table-link.ticker")
    expect(links.first).to_be_visible()
    minimum = a11y.TOUCH_PX if viewport == "phone" else a11y.MOUSE_PX
    low = {}
    for width in (375, 768, 1440):
        page.set_viewport_size({"width": width, "height": 900})
        page.evaluate(_TWO_FRAMES)
        heights = links.evaluate_all("(all) => all.map((e) => e.getBoundingClientRect().height)")
        if min(heights) < minimum:
            low[width] = min(heights)
    assert not low, f"under {minimum}px: {low}"


def test_the_shell_opens_into_sheets_with_full_targets(browse, stack, viewport):
    """The site map, the account menu and the palette (REQ-UX-PHONE-4)."""
    visit = browse(stack.trader)
    page = visit.go("/")
    _settle(page, "/")
    found: dict[str, list[str]] = {}

    def check(name: str) -> None:
        if problems := page_problems(visit, f"trader {name}"):
            found[name] = problems

    visit.open_nav()
    check("site map")
    page.keyboard.press("Escape")
    page.locator("button[data-account-button]").click()
    expect(page.locator("#account-menu")).to_be_visible()
    check("account menu")
    page.keyboard.press("Escape")
    page.locator("button.chrome-search").click()
    expect(page.locator("dialog[data-palette]")).to_be_visible()
    check("palette")
    assert not found, report(found)


def test_every_viewer_page_is_accessible(browse, stack, viewport):
    """REQ-UX-ROLE-6, REQ-ACCT-ROLE-14: a signed-in viewer, on desktop and phone."""
    from tests.e2e.test_journeys_viewer import viewer, viewer_portfolio

    person = viewer(stack, f"a11y-{viewport}")
    # A paper book, as the seeded trader has: P&L, tax and a strategy's
    # orders read the person's own book.
    viewer_portfolio(stack, person, f"Viewer paper book {viewport}")
    visit = browse(person)
    _expect_live_settings_refusals(visit)
    found = _audit(visit, VIEWER_PAGES, "viewer")
    assert not found, report(found)


# Skipped while KNOWN_AXE is empty: nothing is known to be broken.
@pytest.mark.skipif(not KNOWN_AXE, reason="no known axe violations")
@pytest.mark.parametrize(
    ("path", "rule"),
    [pytest.param(path, rule, id=f"{path}-{rule}") for path, rule in KNOWN_AXE]
    or [pytest.param("/", "none", id="none")],
)
def test_known_axe_violation_is_still_there(browse, stack, viewport, path, rule):
    """Fails (xfail) while the app still has the violation; passes once fixed,
    which is the cue to drop it from KNOWN_AXE. Some only show once a page
    has table rows, so not strict."""
    visit = browse(stack.admin)
    page = visit.go(path)
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    _settle(page, path)
    found = [v["id"] for v in record_axe(page, f"admin {path} (known)", viewport)]
    if rule in found:
        pytest.xfail(KNOWN_AXE[(path, rule)])


# ---- the assistant page (CHAT-A11Y-2, CHAT-A11Y-7, CHAT-A11Y-17, CHAT-A11Y-24)

ASSISTANT_NAMES = """
() => [...document.querySelectorAll('app-assistant-page button, app-assistant-page [role=switch], app-assistant-page a[href]')]
  .filter((el) => el.getClientRects().length > 0 && !el.closest('dialog:not([open])'))
  .filter((el) => !(el.getAttribute('aria-label') || el.textContent || '').trim())
  .map((el) => el.outerHTML.slice(0, 80))
"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_assistant_axe_light_and_dark(browse, stack, viewport, scheme):
    """CHAT-A11Y-24: the assistant passes axe, colour contrast included, in both themes."""
    from tests.e2e.test_chat_shell import chat_person, open_assistant, seed_chat

    person = chat_person(stack, viewport, f"a11y-{scheme}")
    visit = browse(person)
    seed_chat(visit, "Contrast chat")
    visit.page.emulate_media(color_scheme=scheme)
    page = open_assistant(visit)
    _settle(page, "/assistant")
    expect(page.get_by_text("Contrast chat").first).to_be_attached()
    violations = new_axe_violations(page, record_axe(page, f"assistant {scheme}", viewport))
    assert not violations, [f"{v['id']} ({v['impact']})" for v in violations]


def test_assistant_names_and_forced_colors(browse, stack, viewport):
    """CHAT-A11Y-2, CHAT-A11Y-7: every control has a name; CHAT-A11Y-17: forced colours keep focus rings."""
    from tests.e2e.test_chat_shell import chat_person, open_assistant, seed_chat

    person = chat_person(stack, viewport, "a11y-names")
    visit = browse(person)
    seed_chat(visit, "Named chat")
    page = open_assistant(visit)
    assert page.evaluate(ASSISTANT_NAMES) == []
    visit.page.emulate_media(forced_colors="active")
    page.reload()
    _settle(page, "/assistant")
    expect(page.get_by_text("Named chat").first).to_be_attached()
    page.keyboard.press("Tab")
    outline = page.evaluate(
        "() => { const s = getComputedStyle(document.activeElement); return s.outlineStyle + ' ' + s.outlineWidth; }"
    )
    assert not outline.startswith("none"), f"focus ring lost in forced colours: {outline}"
    # The skip link covers the brand while it has focus: measure the page at rest.
    page.evaluate("() => document.activeElement.blur()")
    violations = new_axe_violations(page, record_axe(page, "assistant forced colours", viewport))
    # In forced colours the user's own palette sets contrast and axe still reads the
    # author colours; contrast is checked in light and dark above.
    violations = [v for v in violations if v["id"] != "color-contrast"]
    assert not violations, [f"{v['id']} ({v['impact']})" for v in violations]
