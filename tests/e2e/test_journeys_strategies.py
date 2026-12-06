"""Journeys for the redesigned Strategies workspace (critique F2, F10-F15,
F53, F62, F139):

- one Strategies page with the views All, Ranked, On trial and To review
  (admins only), the old addresses landing on the right view,
- a strategy page with its tabs and its printable tear sheet,
- approving: the approval check refuses, a trader is refused, an admin
  overrides with a reason long enough to keep,
- Universes and Model versions in their new home under Strategies.

Each test runs on desktop and on a 375px phone (the ``viewport`` fixture).
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit, serve_stack
from tests.e2e.stack import ACTIVE_IDS, SHADOW_IDS, Stack

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    """A fresh stack for this module: the On trial view expects no test
    book results yet, and under xdist a tick journey from another file may
    already have run on this worker's shared stack."""
    yield from serve_stack(tmp_path_factory, "strategies")


# ---- helpers -----------------------------------------------------------------


def _register_shadow(stack: Stack, sid: str) -> None:
    """A strategy of its own in shadow (on trial), so this journey never
    races the promote journey in test_journeys.py over the seeded ones."""
    from stonks.core.protocols import SurvivalReport
    from stonks.registry.store import StrategyRegistry
    from stonks.store.state import SqliteState
    from stonks.strategies.examples.buy_and_hold import BuyAndHold

    with SqliteState(stack.data_dir / "state.sqlite") as state:
        registry = StrategyRegistry(state=state, artifacts_dir=stack.data_dir / "artifacts")
        if any(s.id == sid for s in registry.list_all()):
            return
        report = SurvivalReport(test_id="oos", passed=True, metrics={"sharpe_oos": 0.4})
        registry.register(BuyAndHold({"ticker": "BBB.US", "allocation": 0.3}), [report], sid)


def _view_tab(page, name: str):
    return page.locator("app-page-tabs").get_by_role("tab", name=name, exact=True)


def _status_dialog_reason(dialog):
    return dialog.locator("textarea[id$='-reason'], input[id$='-reason']")


# ---- the four views ------------------------------------------------------------


def test_strategies_views_all_ranked_on_trial_and_to_review(browse, stack, viewport):
    # Its own strategy on trial: the promote journey in test_journeys.py
    # approves the seeded shadow ones, and it may run first on another worker.
    shadow = f"bah_trial_{viewport}"
    _register_shadow(stack, shadow)
    admin: Visit = browse(stack.admin)
    page = admin.go("/strategies")
    expect(page.get_by_role("heading", level=1)).to_have_text("Strategies")
    # One verb each in the header (F53).
    expect(page.get_by_role("link", name="Build a strategy")).to_be_visible()
    expect(page.get_by_role("link", name="Test in the lab").first).to_be_visible()
    for name in ("All", "Ranked", "On trial", "To review"):
        expect(_view_tab(page, name)).to_be_visible()
    expect(_view_tab(page, "All")).to_have_attribute("aria-selected", "true")

    # All: one decision pill per row (F14), the seeded strategies listed.
    table = page.locator("app-data-table.strategy-table")
    sid = ACTIVE_IDS["AAA.US"]
    expect(table.locator(f"a[href='/strategies/{sid}']")).to_be_visible()
    expect(table.locator("app-decision-pill").first).to_be_visible()
    # No orange decisions: a decision is never "warn" (F15).
    expect(table.locator("app-decision-pill [data-tone='warn']")).to_have_count(0)
    admin.check_page("strategies-all")

    # Status filters and search narrow the list; a search with no match says so.
    page.get_by_role("group", name="Status").get_by_role("button").filter(
        has_text=re.compile(r"^\s*On trial")
    ).click()
    expect(table.locator(f"a[href='/strategies/{shadow}']")).to_be_visible()
    expect(table.locator(f"a[href='/strategies/{sid}']")).to_have_count(0)
    page.locator("#strategy-search").fill("no strategy is called this")
    expect(page.get_by_text("No matches")).to_be_visible()
    page.get_by_role("button", name="Clear search").click()
    expect(table.locator(f"a[href='/strategies/{shadow}']")).to_be_visible()

    # Ranked: nothing has trial days on a fresh stack, so nothing has a rank yet.
    _view_tab(page, "Ranked").click()
    expect(page).to_have_url(re.compile(r"[?&]view=ranked"))
    ranking = page.locator("app-ranked-view")
    expect(ranking.locator("app-data-table")).to_be_visible()
    expect(ranking.get_by_label("Not ranked yet").first).to_be_attached()
    admin.check_page("strategies-ranked")

    # On trial: no test book has a result yet, so one empty state with a way back.
    _view_tab(page, "On trial").click()
    expect(page).to_have_url(re.compile(r"[?&]view=on-trial"))
    trial = page.locator("app-on-trial-view")
    expect(trial).to_contain_text("No test book results yet")
    admin.check_page("strategies-on-trial")
    trial.get_by_role("button", name="See all strategies").click()
    expect(_view_tab(page, "All")).to_have_attribute("aria-selected", "true")

    # To review (admins): strategies on trial first, the approved ones folded.
    _view_tab(page, "To review").click()
    expect(page).to_have_url(re.compile(r"[?&]view=review"))
    review = page.locator("app-review-view")
    queue = review.locator("section.queue")
    expect(queue.locator(f"a[href='/strategies/{shadow}?tab=review']")).to_be_visible()
    expect(review.locator("details.approved-group")).not_to_have_attribute("open", "")
    # Paper money only on this stack: the stamp says so (F116).
    expect(review.locator(".money-line app-mode-stamp")).to_contain_text("PAPER")
    admin.check_page("strategies-review")
    # The whole row opens the strategy's Review tab (F117).
    queue.locator(f"a[href='/strategies/{shadow}?tab=review']").click()
    expect(page).to_have_url(re.compile(rf"/strategies/{shadow}\?tab=review"))
    expect(_view_tab(page, "Review")).to_have_attribute("aria-selected", "true")
    admin.guard.assert_clean()


def test_old_strategy_addresses_land_on_the_right_view(browse, stack, viewport):
    admin: Visit = browse(stack.admin)
    for old, view, tab in (
        ("/leaderboard", r"view=ranked", "Ranked"),
        ("/paper", r"view=on-trial", "On trial"),
        ("/shadow", r"view=on-trial", "On trial"),
        ("/go-live", r"view=review", "To review"),
    ):
        page = admin.go(old)
        expect(page).to_have_url(re.compile(rf"/strategies\?{view}"))
        expect(_view_tab(page, tab)).to_have_attribute("aria-selected", "true")
    shadow = SHADOW_IDS[viewport]
    page = admin.go(f"/go-live?strategy={shadow}")
    expect(page).to_have_url(re.compile(rf"/strategies/{shadow}\?tab=review"))

    # A trader has no To review view: the old address and ?view=review show All.
    trader: Visit = browse(stack.trader)
    page = trader.go("/strategies?view=review")
    expect(_view_tab(page, "To review")).to_have_count(0)
    expect(_view_tab(page, "All")).to_have_attribute("aria-selected", "true")
    page = trader.go("/go-live")
    expect(page.get_by_role("heading", level=1)).to_have_text("Strategies")
    expect(_view_tab(page, "All")).to_have_attribute("aria-selected", "true")
    trader.check_page("strategies-trader")
    page = trader.go("/leaderboard")
    expect(_view_tab(page, "Ranked")).to_have_attribute("aria-selected", "true")
    trader.guard.assert_clean()


# ---- one strategy and its tear sheet ----------------------------------------------


def test_a_strategy_page_and_its_tear_sheet(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    sid = ACTIVE_IDS["BBB.US"]
    name = v.api("GET", f"/api/strategies/{sid}").json()["name"]
    page = v.go("/strategies")
    page.locator("app-data-table.strategy-table").locator(f"a[href='/strategies/{sid}']").click()
    expect(page).to_have_url(re.compile(rf"/strategies/{sid}$"))
    expect(page.get_by_role("heading", level=1)).to_have_text(name)

    # The trial strip, the stage bar and the verdict in one line (F10-F12).
    strip = page.get_by_role("region", name="Trial result", exact=True)
    for label in ("Trial return", "Worst drop", "Days on trial", "Approval check"):
        expect(strip).to_contain_text(label)
    expect(page.locator("app-stage-bar")).to_contain_text("Approved")
    # Seeded with an override: the stage bar says how it was approved (F10).
    expect(page.locator("app-stage-bar")).to_contain_text("override")
    expect(page.locator("app-strategy-verdict")).to_be_visible()
    # Not from a Studio draft, so the one test verb is the Lab (F53).
    test_link = page.get_by_role("link", name="Test in the lab").first
    expect(test_link).to_have_attribute("href", f"/lab?strategy={sid}")
    v.check_page("strategy-overview")

    for tab in ("Results", "Review", "Details"):
        _view_tab(page, tab).click()
        expect(page).to_have_url(re.compile(rf"[?&]tab={tab.lower()}"))
        expect(_view_tab(page, tab)).to_have_attribute("aria-selected", "true")
    # A trader sees why the status controls are locked.
    _view_tab(page, "Review").click()
    expect(page.get_by_role("button", name="Retire", exact=True)).to_be_disabled()
    expect(page.locator("app-permission-note").first).to_be_visible()
    v.check_page("strategy-review-tab")

    # The printable tear sheet, from the Results tab.
    _view_tab(page, "Results").click()
    page.get_by_role("link", name="Printable tear sheet").click()
    expect(page).to_have_url(re.compile(rf"/strategies/{sid}/tearsheet$"))
    expect(page.get_by_role("heading", level=1)).to_contain_text(name)
    for heading in ("Test book value", "Approval check", "Robustness tests", "Status history"):
        expect(page.get_by_role("heading", name=heading, exact=True)).to_be_visible()
    expect(page.get_by_role("region", name="Verdict", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="Test in the lab")).to_have_attribute(
        "href", re.compile(rf"/lab\?strategy={sid}")
    )
    v.check_page("strategy-tearsheet")

    # A strategy that does not exist says so in words.
    page = v.go("/strategies/no_such_strategy_e2e")
    v.guard.expect_refusal(404, r"/api/strategies/no_such_strategy_e2e", "unknown strategy")
    expect(page.locator("app-error-state")).to_contain_text("Could not load this strategy")


# ---- approving ---------------------------------------------------------------------


def test_the_approval_check_refuses_then_an_admin_overrides(browse, stack, viewport):
    sid = f"bah_review_{viewport}"
    _register_shadow(stack, sid)
    promote_url = rf"/api/strategies/{sid}/promote$"

    # A trader: no Approve, no Override, and the server refuses anyway.
    trader: Visit = browse(stack.trader)
    trader.guard.expect_refusal(403, promote_url, "traders cannot promote")
    page = trader.go(f"/strategies/{sid}")
    name = trader.api("GET", f"/api/strategies/{sid}").json()["name"]
    expect(page.get_by_role("heading", level=1)).to_have_text(name)
    expect(page.get_by_role("button", name="Approve", exact=True)).to_have_count(0)
    expect(page.get_by_role("button", name="Override…")).to_have_count(0)
    refused = trader.api("POST", f"/api/strategies/{sid}/promote", data={"reason": "trader tries"})
    assert refused.status == 403
    trader.guard.assert_clean()

    admin: Visit = browse(stack.admin)
    admin.guard.expect_refusal(409, promote_url, "the approval check has not passed")
    # The approval check refuses a plain approval, naming the failed checks.
    refused = admin.api("POST", f"/api/strategies/{sid}/promote", data={"reason": "no override"})
    assert refused.status == 409, refused.status
    assert admin.api("GET", f"/api/strategies/{sid}").json()["status"] == "shadow"

    page = admin.go(f"/strategies/{sid}")
    # The verdict is one line, with the number of checks that pass (F12).
    expect(page.get_by_role("region", name="Trial result", exact=True)).to_contain_text(
        "Approval check"
    )
    expect(page.get_by_role("button", name="Approve", exact=True)).to_have_count(0)
    page.get_by_role("button", name="Override…").click()
    dialog = page.locator("dialog[open]")
    expect(dialog).to_contain_text("without passing the check")
    expect(dialog.locator("app-mode-stamp")).to_contain_text("PAPER")
    override = dialog.get_by_role("button", name="Override and approve")
    # The reason is kept in the audit history: too short holds the button.
    _status_dialog_reason(dialog).fill("too short")
    expect(override).to_be_disabled()
    expect(dialog).to_contain_text("more to go")
    admin.check_page("strategy-override-short-reason")
    _status_dialog_reason(dialog).fill("Seeded e2e strategy, override kept on purpose.")
    typed = dialog.locator("input[id$='-typed']")
    if typed.count():
        typed.fill("override")
    expect(override).to_be_enabled()
    with page.expect_response(
        lambda r: r.request.method == "POST" and re.search(promote_url, r.url) is not None
    ) as promoted:
        override.click()
    assert promoted.value.ok, promoted.value.status
    assert admin.api("GET", f"/api/strategies/{sid}").json()["status"] == "active"
    # The stage bar says it was approved by an override (F10).
    expect(page.locator("app-stage-bar")).to_contain_text("override")

    # To review now folds it under Approved, with a quiet "by override" tag.
    page = admin.go("/strategies?view=review")
    group = page.locator("app-review-view details.approved-group")
    group.locator("summary").click()
    row_link = group.locator(f"a[href='/strategies/{sid}?tab=review']")
    expect(row_link).to_be_visible()
    expect(page.locator("app-review-view section.queue")).not_to_contain_text(name)
    admin.check_page("strategies-review-approved")
    history = admin.api("GET", f"/api/strategies/{sid}/history").json()
    rows = history if isinstance(history, list) else history["items"]
    assert any(r.get("override") and r.get("to_status") == "active" for r in rows), rows


# ---- Universes and Model versions under Strategies -----------------------------------


def _strategies_workspace_is_current(v: Visit) -> None:
    """The chrome bar names the Strategies workspace (the bottom nav marks it on phones)."""
    page = v.page
    if v.phone:
        expect(
            page.locator("app-bottom-nav").get_by_role("link", name="Strategies")
        ).to_have_attribute("aria-current", "page")
    else:
        expect(page.locator("app-workspace-menu .ws-name")).to_have_text("Strategies")


def test_universes_and_model_versions_live_under_strategies(browse, stack, viewport):
    trader: Visit = browse(stack.trader)
    page = trader.page
    trader.go("/strategies")
    nav = trader.open_nav()
    nav.get_by_role("link", name="Universes", exact=True).click()
    expect(page).to_have_url(re.compile(r"/universes$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Universes")
    _strategies_workspace_is_current(trader)
    # Index history hides while there is none (F118).
    expect(page.get_by_role("heading", name="Index history")).to_have_count(0)
    trader.check_page("universes-under-strategies")

    # A new universe needs a name: the form says so and creates nothing.
    page.get_by_role("button", name="New universe").click()
    page.get_by_role("button", name="Create universe").click()
    expect(page.get_by_text("Enter a name.")).to_be_visible()
    expect(page).to_have_url(re.compile(r"/universes$"))
    trader.check_page("universes-create-refused")

    # Model versions are admins only: a trader is turned away, in words, and
    # the address stays the one asked for (F83).
    page = trader.go("/strategies/models")
    expect(page.get_by_role("heading", level=1)).to_have_text("No access")
    expect(page).to_have_url(re.compile(r"/strategies/models$"))
    trader.guard.assert_clean()

    admin: Visit = browse(stack.admin)
    page = admin.go("/strategies/models")
    expect(page.get_by_role("heading", level=1)).to_have_text("Model versions")
    _strategies_workspace_is_current(admin)
    expect(page.get_by_role("heading", name=re.compile(r"^Candidates"))).to_be_visible()
    expect(page.get_by_text("No candidates")).to_be_visible()
    expect(page.get_by_role("heading", name="Retrain")).to_be_visible()
    admin.check_page("strategies-models")
    # The old address still opens the page.
    page = admin.go("/ops/models")
    expect(page.get_by_role("heading", level=1)).to_have_text("Model versions")
    # An id that is not "models" is still a strategy page.
    page = admin.go(f"/strategies/{ACTIVE_IDS['AAA.US']}")
    expect(page.locator("app-strategy-verdict")).to_be_visible()
    admin.guard.assert_clean()
