"""Journeys for the Lab and for approving a strategy (docs/design/ux-ease.md,
flows 4 and 5, changes 6, 7 and 8), on a 390 x 844 phone with touch:

- a first test: only the strategy and the tickers change, then Test it runs
  the Quick tests on the last 12 months, daily; no PSR, MCPT or p-value shows
  outside Advanced; the result leads with the verdict, focus lands on its
  heading, and the one live region says "Test started" and the verdict,
  never a percentage; the next visit starts from the remembered inputs;
- the suite chips under Advanced explain each test on tap, in place, with no
  hover-only title anywhere in the form or the result;
- an admin approves a strategy on trial (override) and the ticket says that
  Default starts following it on paper; the Follow panel then reads "You
  follow it in Default, Paper." with no error.
"""

from __future__ import annotations

import json
import re
from datetime import date

import pytest
from playwright.sync_api import Page, expect

from stonks.core.protocols import SurvivalReport
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.e2e.conftest import Visit
from tests.e2e.stack import Stack
from tests.e2e.step_up import post_with_fresh_code
from tests.e2e.test_journeys import fill_status_dialog
from tests.e2e.ticker_field import add_tickers, chip

pytestmark = pytest.mark.e2e

PHONE = {"width": 390, "height": 844}
JARGON = re.compile(r"\bPSR\b|\bMCPT\b|p-value", re.I)


@pytest.fixture
def viewport() -> str:
    """Every journey here is a phone journey (touch on, 390 x 844 set below)."""
    return "phone"


def _lab(v: Visit) -> Page:
    v.page.set_viewport_size(PHONE)
    page = v.go("/lab")
    expect(page.locator("#lab-simple")).to_be_visible()
    return page


def _one_year_before(day: date) -> date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 February
        return day.replace(year=day.year - 1, day=28)


def test_a_first_test_changes_only_the_strategy_and_the_tickers(browse, stack: Stack):
    v = browse(stack.trader)
    page = _lab(v)
    simple = page.locator("#lab-simple")
    advanced = page.locator("details#lab-advanced")

    # What a first test needs, then the defaults in one sentence; the rest is folded.
    expect(advanced).not_to_have_attribute("open", "")
    expect(simple.locator(".defaults")).to_have_text("Quick tests on the last 12 months, daily.")
    expect(simple).to_contain_text("Usually under a minute.")
    expect(simple.get_by_role("button", name=re.compile(r"^Change strategy"))).to_have_count(0)
    assert not JARGON.search(page.locator("main").inner_text())

    # Field 1: the strategy, searched inline and picked with one tap.
    search = simple.get_by_role("searchbox", name=re.compile(r"^Search \d+ strategies"))
    search.fill("momentum")
    simple.get_by_role("radio", name=re.compile(r"^Momentum\b")).first.check()
    # Field 2: the tickers.
    add_tickers(page.locator("#st-tickers-input"), ["AAA.US", "BBB.US"])
    v.check_page("ux-lab-first-test")

    with page.expect_request(
        lambda r: r.method == "POST" and r.url.endswith("/api/lab/runs")
    ) as sent:
        simple.get_by_role("button", name="Test it").click()
    body = json.loads(sent.value.post_data or "{}")
    assert body["preset"] == "quick"
    assert body["interval"] == "1d"
    assert body["universe"] == ["AAA.US", "BBB.US"]
    end = date.fromisoformat(body["end"])
    assert date.fromisoformat(body["start"]) == _one_year_before(end)
    assert "register_if_passes" not in body and "register_strategy" not in body

    # The page's polite live region: the start, then the verdict, never a
    # percentage. The live progress block keeps its own region for steps.
    result = page.locator(".result-panel")
    live = result.locator(".panel-body > [aria-live]")
    expect(live).to_have_count(1)
    expect(live).to_have_attribute("aria-live", "polite")
    expect(live).to_have_text(re.compile(r"Test started|Held up\.|Did not hold up\."))

    verdict = result.locator("#lab-verdict")
    expect(verdict).to_have_text(re.compile(r"^(Held up|Did not hold up)\.$"), timeout=180_000)
    expect(live).to_have_text(re.compile(r"^(Held up|Did not hold up)\. It "))
    assert "%" not in live.inner_text()
    for region in result.locator("[aria-live]").all():
        assert region.get_attribute("aria-live") == "polite"
        assert "%" not in region.inner_text()
    # Focus lands on the verdict heading; a failed verdict leads with the failed tests.
    expect(verdict).to_be_focused()
    expect(result.locator(".best-score")).to_contain_text("Best score on past data (tuned):")
    if verdict.inner_text().startswith("Did not"):
        first = result.locator(".survival .test").first
        expect(first).to_have_class(re.compile(r"\bfailed\b"))
    assert not JARGON.search(page.locator("main").inner_text())
    v.check_page("ux-lab-verdict")

    # The next visit starts from the remembered inputs: pick nothing, Test it.
    page = _lab(v)
    simple = page.locator("#lab-simple")
    expect(simple.locator(".option.selected .name")).to_have_text("Momentum")
    expect(chip(page.locator("#st-tickers-input"), "AAA.US")).to_be_visible()
    v.guard.assert_clean()


def test_test_hints_show_on_tap_and_nothing_hides_behind_hover(browse, stack: Stack):
    v = browse(stack.trader)
    page = _lab(v)
    # Every other field of the form is one disclosure away, unchanged.
    page.locator("#lab-view-advanced").click()
    expect(page.locator("details#lab-advanced")).to_have_attribute("open", "")
    page.get_by_role("tab", name="Lab run").click()
    form = page.locator("#lab-panel-lab_run")
    chip = form.locator(".suite-list button.chip").first
    expect(chip).to_have_attribute("aria-expanded", "false")
    box = chip.bounding_box()
    assert box and box["height"] >= 44, box
    chip.tap()
    expect(chip).to_have_attribute("aria-expanded", "true")
    expect(form.locator("#lr-chip-hint")).to_contain_text("Guards against")
    v.check_page("ux-lab-chip-hint")

    # Plain words for the shuffle test's fields.
    form.get_by_role("radio", name=re.compile("^Full")).check()
    expect(form.get_by_label("Number of reshuffles")).to_be_attached()
    expect(form.get_by_label("Chance it is luck, at most")).to_be_attached()
    assert "p-value" not in form.inner_text()

    # No element of the form or the result is explained only by a title.
    titled = page.locator("#lab-simple [title], #lab-advanced [title], .result-panel [title]")
    expect(titled).to_have_count(0)

    # The open state is remembered in this browser.
    page = _lab(v)
    expect(page.locator("details#lab-advanced")).to_have_attribute("open", "")
    v.guard.assert_clean()


def _shadow_strategy(stack: Stack, sid: str) -> None:
    with SqliteState(stack.data_dir / "state.sqlite") as state:
        registry = StrategyRegistry(state=state, artifacts_dir=stack.data_dir / "artifacts")
        report = SurvivalReport(test_id="oos", passed=True, metrics={"sharpe_oos": 1.2})
        registry.register(BuyAndHold({"ticker": "AAA.US", "allocation": 0.3}), [report], sid)


def test_approve_then_follow_ends_without_an_error(browse, stack: Stack):
    sid = "bah_ux_follow"
    _shadow_strategy(stack, sid)
    v = browse(stack.admin)
    v.page.set_viewport_size(PHONE)
    page = v.go(f"/strategies/{sid}")
    follow = page.locator("app-follow-panel")
    expect(follow.get_by_role("button", name="Follow")).to_be_visible()

    # The override names who starts following before the admin confirms.
    page.get_by_role("button", name="Override…").click()
    dialog = page.locator("dialog[open]")
    ticket = dialog.locator(".ticket")
    expect(ticket).to_contain_text("After approval")
    expect(ticket).to_contain_text("Default follows it, Paper")
    expect(ticket.locator("app-mode-stamp")).to_contain_text("PAPER")
    v.check_page("ux-approve-ticket")
    fill_status_dialog(dialog, "override", "Owner test of the follow flow on paper.")
    # STRAT3: approving needs a fresh second factor; a stale one asks for it.
    post_with_fresh_code(
        v,
        stack.admin,
        page.get_by_role("button", name="Override and approve").click,
        rf"/api/strategies/{sid}/promote$",
    )

    # The panel reads the follows again: Default already follows it, on paper.
    follow = page.locator("app-follow-panel")
    expect(follow.locator(".lead")).to_have_text("You follow it in Default, Paper.")
    expect(follow).to_contain_text("Change mode")
    expect(follow.get_by_role("button", name="Follow")).to_have_count(0)
    # No refusal on the way: the guard fails the journey on any 4xx or console error.
    v.check_page("ux-follow-after-approval")
    v.guard.assert_clean()
