"""axe-core on every page of the console, on desktop and on a phone, and
no sideways scroll at phone width.

One test per viewport signs in once and visits every route, so a failure
lists all pages with violations at once. The journeys also record axe
results for the states they reach (dialogs, results) in
``test-results/axe-report.json``.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import KNOWN_AXE, new_axe_violations, record_axe
from tests.e2e.stack import ACTIVE_IDS, Stack

pytestmark = pytest.mark.e2e

ADMIN_PAGES = (
    "/",
    "/profile",
    "/portfolios",
    "/data/backfill",
    "/insights",
    "/insights/risk",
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
    "/insights/cash-flows",
    "/insights/report",
    "/insights/history",
    "/insights/behaviour",
    "/insights/tax",
    "/going-live?portfolio=pf_default",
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
    "/lab/research",
    # Phase 23
    "/journal",
    # Jobs and the lab's job pages (REQ-API-MOB-6)
    "/ops/jobs",
    "/lab/sweeps",
    "/lab/signal-ic",
)
TRADER_PAGES = (
    "/",
    "/insights",
    "/insights/risk",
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
    """The trader's pages, with Going live for their own portfolio (F3)."""
    return (*TRADER_PAGES, f"/going-live?portfolio={stack.trader_portfolio}")


def _expect_live_settings_refusals(visit) -> None:
    """Going live reads the account profile, which is 404 until saved."""
    visit.guard.expect_refusal(404, r"/live/account-profile$", "no account profile saved yet")


# Pages that hold an event stream open (the assistant follows the model slot's
# events, CHAT-MODEL-2), so they never go network idle.
LIVE_PATHS = ("/assistant",)


def _settle(page, path: str) -> None:
    page.wait_for_load_state("load" if path.startswith(LIVE_PATHS) else "networkidle")


def _audit(visit, pages, who: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for path in pages:
        page = visit.go(path)
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        _settle(page, path)
        violations = new_axe_violations(page, record_axe(page, f"{who} {path}", visit.viewport))
        problems = [f"{v['id']} ({v['impact']})" for v in violations]
        if visit.phone:
            scroll, client = page.evaluate(
                "() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]"
            )
            if scroll > client:
                problems.append(f"scrolls sideways ({scroll}px in {client}px)")
        if problems:
            found[f"{who} {path}"] = problems
    return found


def test_every_page_has_no_axe_violations(browse, stack, viewport):
    found: dict[str, list[str]] = {}

    signed_out = browse()
    page = signed_out.go("/login")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    if violations := record_axe(page, "signed out /login", viewport):
        found["signed out /login"] = [v["id"] for v in violations]

    admin = browse(stack.admin)
    _expect_live_settings_refusals(admin)
    found |= _audit(admin, ADMIN_PAGES, "admin")
    trader = browse(stack.trader)
    _expect_live_settings_refusals(trader)
    found |= _audit(trader, _trader_pages(stack), "trader")
    assert not found, "axe or phone width problems:\n" + "\n".join(
        f"{k}: {v}" for k, v in found.items()
    )


def test_every_viewer_page_has_no_axe_violations(browse, stack, viewport):
    """REQ-UX-ROLE-6, REQ-ACCT-ROLE-14: a signed-in viewer, on desktop and phone."""
    from tests.e2e.test_journeys_viewer import viewer, viewer_portfolio

    person = viewer(stack, f"a11y-{viewport}")
    # A paper book, as the seeded trader has: P&L, tax and a strategy's
    # orders read the person's own book.
    viewer_portfolio(stack, person, f"Viewer paper book {viewport}")
    visit = browse(person)
    _expect_live_settings_refusals(visit)
    found = _audit(visit, VIEWER_PAGES, "viewer")
    assert not found, "axe or phone width problems:\n" + "\n".join(
        f"{k}: {v}" for k, v in found.items()
    )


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
    violations = new_axe_violations(page, record_axe(page, "assistant forced colours", viewport))
    # In forced colours the user's own palette sets contrast and axe still reads the
    # author colours; contrast is checked in light and dark above.
    violations = [v for v in violations if v["id"] != "color-contrast"]
    assert not violations, [f"{v['id']} ({v['impact']})" for v in violations]
