"""The Studio's market check, schedule and score, and a step switched off
(REQ-FLOW-BLOCK-3, -4, -6, REQ-FLOW-WIRE-4, -6).

With ``STONKS_E2E_SHOTS=<folder>`` it also saves the page at 375, 768 and
1440 px, light and dark, in English and Greek, for a design review.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import Visit
from tests.e2e.flow_steps import show, step

pytestmark = pytest.mark.e2e

SHOTS = os.environ.get("STONKS_E2E_SHOTS")
WIDTHS = (375, 768, 1440)


def _flow() -> dict[str, Any]:
    return {
        "blocks": [
            {"id": "names", "kind": "names.daily_run"},
            {
                "id": "up",
                "kind": "measure.formula",
                "set": {"expression": "$close / Mean($close, 20) - 1"},
                "in": {"prices": "names"},
            },
            {"id": "score", "kind": "measure.score", "in": {"number": "up"}},
            {"id": "close", "kind": "measure.close", "in": {"prices": "names"}},
            {
                "id": "avg",
                "kind": "measure.sma",
                "set": {"period": 4, "every": "1w"},
                "in": {"prices": "names"},
            },
            {
                "id": "buy",
                "kind": "decide.when",
                "set": {"all": [["score", ">", 0.5], ["close", ">", "avg"]]},
                "in": {"score": "score", "close": "close", "avg": "avg"},
            },
            {"id": "days", "kind": "decide.schedule", "set": {"every": "week"}},
            {
                "id": "hold",
                "kind": "decide.hold",
                "set": {"stop_loss": 0.08},
                "in": {"names": "names", "buy": "buy", "rank": "score", "days": "days"},
            },
            {"id": "size", "kind": "size.equal", "in": {"picks": "hold"}},
            {"id": "out", "kind": "targets", "in": {"weights": "size"}},
        ]
    }


def _draft(v: Visit, name: str) -> str:
    made = v.api("POST", "/api/studio/drafts", data={"name": name, "kind": "rule", "flow": _flow()})
    assert made.ok, made.text()
    draft_id = str(made.json()["id"])
    v.go(f"/studio/{draft_id}")
    expect(v.page.get_by_role("heading", level=1)).to_have_text(name)
    return draft_id


def _values_ready(page: Page) -> None:
    expect(page.locator("app-values-strip")).to_contain_text(
        re.compile(r"Showing \d+ of \d+ stocks|Φαίνονται"), timeout=30_000
    )


def test_a_market_check_is_added_switched_off_and_named_before_a_trial(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    _draft(v, f"Engine {viewport}")
    _values_ready(page)
    if viewport == "desktop":
        show(page, "Steps")
    expect(page.get_by_text(re.compile(r"^Stocks compared: \d+"))).to_be_visible()

    # An open connection offers what fits: one tap adds it and connects it.
    step(page, "Hold").click()
    form = page.locator("app-block-form")
    form.get_by_role("button", name="Market is calm", exact=True).click()
    expect(form.locator("#in-market")).not_to_have_value("")
    if v.phone:
        page.locator("app-sheet").get_by_role("button", name="Close").click()

    step(page, "Market is calm").click()
    form.get_by_role("button", name="Switch it off").click()
    expect(form.get_by_text("This step is off.")).to_be_visible()
    if v.phone:
        page.locator("app-sheet").get_by_role("button", name="Close").click()
    off = page.locator('app-flow-steps .step[data-state="off"]')
    expect(off).to_have_count(1)
    expect(off).to_contain_text("Off")
    v.check_page("studio-engine")

    page.get_by_role("tab", name=re.compile("Ship")).click()
    expect(page.locator(".off-steps")).to_contain_text("Market is calm")


@pytest.mark.skipif(not SHOTS, reason="set STONKS_E2E_SHOTS to a folder to save the shots")
@pytest.mark.parametrize("viewport", ["desktop"], indirect=True)
def test_shots_of_the_engine_for_a_design_review(browse, stack, viewport):
    out = Path(str(SHOTS))
    out.mkdir(parents=True, exist_ok=True)
    v: Visit = browse(stack.trader)
    page = v.page
    draft_id = _draft(v, "Engine review")
    now = v.api("GET", f"/api/studio/drafts/{draft_id}/flow").json()
    edits = [
        {"op": "add_block", "block": {"id": "calm", "kind": "decide.market"}},
        {"op": "connect", "to": "hold", "input": "market", "from": "calm"},
        {"op": "set_off", "id": "calm", "off": True},
    ]
    v.api(
        "POST",
        f"/api/studio/drafts/{draft_id}/flow/edits",
        data={"revision": now["revision"], "edits": edits},
    )
    for language in ("en", "el"):
        for scheme in ("light", "dark"):
            page.evaluate(
                "([l, s]) => { localStorage.setItem('stonks.language', l);"
                " localStorage.setItem('stonks.theme', s); }",
                [language, scheme],
            )
            for width in WIDTHS:
                page.set_viewport_size({"width": width, "height": 900})
                v.go(f"/studio/{draft_id}")
                _values_ready(page)
                tag = f"{width}-{scheme}-{language}"
                page.locator("app-flow-build app-segmented").get_by_role("radio").nth(0).click()
                page.wait_for_timeout(1000)
                page.screenshot(path=str(out / f"map-{tag}.png"), full_page=True)
                page.locator("app-flow-build app-segmented").get_by_role("radio").nth(1).click()
                page.wait_for_timeout(300)
                page.screenshot(path=str(out / f"steps-{tag}.png"), full_page=True)
                for block in ("hold", "calm", "up", "score"):
                    page.locator(f'app-flow-steps [data-block="{block}"]').click()
                    page.wait_for_timeout(500)
                    page.locator("app-block-form").screenshot(
                        path=str(out / f"form-{block}-{tag}.png")
                    )
                    if width < 1100:
                        page.keyboard.press("Escape")
                        page.wait_for_timeout(300)
                page.locator("#tab-ship").click()
                page.wait_for_timeout(500)
                page.screenshot(path=str(out / f"ship-{tag}.png"), full_page=True)
