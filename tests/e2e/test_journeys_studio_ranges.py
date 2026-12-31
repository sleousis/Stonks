"""Journeys of the Studio around a test (REQ-STRAT-STUDIO-20,
REQ-FLOW-BLOCK-16, REQ-FLOW-MIG-3):

- a range the lab may try is set on a block, said by every view and named
  before the lab run,
- a list of names somebody typed says it was chosen knowing what happened
  later, beside the block and before a test, and
- a registered strategy made of rules shows its map, steps and words, with
  nothing to change.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit
from tests.e2e.flow_steps import show, step

pytestmark = pytest.mark.e2e


def _dip_spec(v: Visit) -> dict:
    templates = v.api("GET", "/api/studio/templates").json()
    return next(t["spec"] for t in templates if t["id"].startswith("rsi"))


def draft_with_a_list(v: Visit, name: str) -> str:
    """A draft over a list typed by hand, opened on its Build tab."""
    spec = _dip_spec(v)
    spec["universe"] = {**spec["universe"], "tickers": ["AAA.US", "BBB.US"]}
    made = v.api("POST", "/api/studio/drafts", data={"name": name, "kind": "rule", "spec": spec})
    assert made.ok, made.text()
    v.go(f"/studio/{made.json()['id']}")
    expect(step(v.page, "Buy when")).to_be_visible()
    return made.json()["id"]


def register_rules(v: Visit, sid: str) -> None:
    """A strategy made of rules, on trial."""
    from stonks.core.protocols import SurvivalReport
    from stonks.registry.store import StrategyRegistry
    from stonks.store.state import SqliteState
    from stonks.strategies.rule_based import RuleStrategy

    spec = _dip_spec(v)
    with SqliteState(v.stack.data_dir / "state.sqlite") as state:
        registry = StrategyRegistry(state=state, artifacts_dir=v.stack.data_dir / "artifacts")
        if not any(s.id == sid for s in registry.list_all()):
            report = SurvivalReport(test_id="oos", passed=True, metrics={"sharpe_oos": 0.4})
            registry.register(RuleStrategy({"spec": spec}), [report], sid)


def test_a_range_for_the_lab_and_a_list_chosen_late(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    draft_with_a_list(v, f"Ranges {viewport}")
    show(page, "Steps")
    hindsight = "Chosen knowing what happened later. List made on"
    expect(page.locator("app-flow-steps .step-note")).to_contain_text(hindsight)

    step(page, "How hard it fell or rose").click()
    ranges = page.locator("app-try-range")
    with page.expect_response(lambda r: r.url.endswith("/flow/edits") and r.ok):
        ranges.get_by_role("button", name=re.compile("^Try a range")).click()
    expect(ranges.get_by_role("spinbutton")).to_have_count(2)
    expect(ranges).to_contain_text("1 of 3 ranges used")
    v.check_page("studio-try-range")
    if v.phone:
        page.locator("app-block-form").get_by_role("button", name="Close").click()
    expect(step(page, "How hard it fell or rose")).to_contain_text("The lab tries 2 to 3 days")
    show(page, "In words")
    words = page.locator("app-flow-words")
    expect(words).to_contain_text("The lab tries 2 to 3 days")
    expect(words.locator(".said-note")).to_contain_text(hindsight)

    page.get_by_role("tab", name=re.compile("Test")).click()
    expect(page.locator("app-tries-note")).to_contain_text("2 to 3 days")
    expect(page.locator("app-practice-note")).to_contain_text("Chosen knowing what happened later")
    v.check_page("studio-test-with-range")
    v.guard.assert_clean()


def test_a_registered_strategy_shows_its_rules_to_read(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    sid = f"dip_rules_{viewport}"
    register_rules(v, sid)
    v.go(f"/strategies/{sid}?tab=rules")
    rules = page.locator("app-strategy-rules")
    expect(step(page, "Buy when")).to_be_visible()
    for view in ("Map", "Steps", "In words"):
        show(page, view)
        expect(rules).to_contain_text("Buy when")
        # finding a block in the map changes nothing
        changes = ".add-btn, input:not([type=search]), select, textarea"
        expect(rules.locator(changes)).to_have_count(0)
        v.check_page(f"strategy-rules-{view.lower().replace(' ', '-')}")
    show(page, "Map")
    step(page, "Buy when").click()
    expect(rules.locator("div.block")).to_contain_text("“How hard it fell or rose” is under 10")
    v.guard.assert_clean()
