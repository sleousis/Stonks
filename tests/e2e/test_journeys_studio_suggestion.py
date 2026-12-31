"""A suggested change to a strategy, drawn before and after, and a copy for
another member (REQ-FLOW-AI-1, -2, REQ-FLOW-SHARE-2).

The suggestions are posted the way the assistant's tool posts them, so no
model runs. With ``STONKS_E2E_SHOTS=<folder>`` it also saves the pages at 375,
768 and 1440 px, light and dark, in English and Greek, for a design review.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit
from tests.e2e.test_journeys_studio_engine import WIDTHS

pytestmark = pytest.mark.e2e

SHOTS = os.environ.get("STONKS_E2E_SHOTS")


def _flow() -> dict[str, Any]:
    return {
        "hypothesis": "People sell too much on a bad day.",
        "blocks": [
            {"id": "names", "kind": "names.typed", "set": {"tickers": ["AAPL.US", "MSFT.US"]}},
            {"id": "rsi", "kind": "measure.rsi", "set": {"period": 14}, "in": {"prices": "names"}},
            {
                "id": "buy",
                "kind": "decide.when",
                "set": {"is": ["rsi", "<", 30]},
                "in": {"rsi": "rsi"},
            },
            {
                "id": "hold",
                "kind": "decide.hold",
                "set": {"stop_loss": 0.08},
                "in": {"names": "names", "buy": "buy", "rank": "rsi"},
            },
            {"id": "size", "kind": "size.equal", "in": {"picks": "hold"}},
            {"id": "out", "kind": "targets", "in": {"weights": "size"}},
        ],
    }


EDITS: list[dict[str, Any]] = [
    {"op": "set_fields", "id": "rsi", "set": {"period": 2}},
    {
        "op": "add_block",
        "block": {
            "id": "slow",
            "kind": "measure.sma",
            "set": {"period": 200},
            "in": {"prices": "names"},
        },
    },
    {
        "op": "add_block",
        "block": {"id": "close", "kind": "measure.close", "in": {"prices": "names"}},
    },
    {
        "op": "add_block",
        "block": {
            "id": "sell",
            "kind": "decide.when",
            "set": {"is": ["close", ">", "slow"]},
            "in": {"close": "close", "slow": "slow"},
        },
    },
    {"op": "connect", "to": "hold", "input": "sell", "from": "sell"},
]


def _made(v: Visit, path: str, **data: Any) -> dict[str, Any]:
    answer = v.api("POST", path, data=data)
    assert answer.ok, answer.text()
    return answer.json()


def _draft(v: Visit, name: str) -> str:
    return str(_made(v, "/api/studio/drafts", name=name, kind="rule", flow=_flow())["id"])


def _suggest(v: Visit, draft: str) -> str:
    flow = v.api("GET", f"/api/studio/drafts/{draft}/flow").json()
    made = _made(
        v,
        "/api/studio/proposals",
        draft_id=draft,
        revision=flow["revision"],
        said_back="Buy after a sharper fall, and compare the price with its long average.",
        edits=EDITS,
        chosen=[{"block": "slow", "setting": "period"}],
    )
    return str(made["id"])


def _missing(v: Visit) -> str:
    made = _made(
        v,
        "/api/studio/proposals",
        name="Buy on good news",
        said_back="Buy a stock the moment good news about it comes out.",
        missing=["Reading the news about a company"],
    )
    return str(made["id"])


def test_a_suggestion_is_seen_drawn_accepted_and_undone(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    draft = _draft(v, f"Dip {viewport}")
    _suggest(v, draft)
    v.go(f"/studio/{draft}")
    page.locator(".band.suggestion a").click()
    expect(page.locator("app-suggestion-page .said")).to_contain_text("Buy after a sharper fall")
    drawn = page.locator("app-flow-map")
    expect(drawn.locator('[data-block="rsi"]')).to_have_attribute("data-change", "changed")
    expect(drawn.locator('[data-block="slow"]')).to_have_attribute("data-change", "added")
    v.check_page("studio-suggestion")
    v.check_touch_targets("studio-suggestion")

    page.locator("#suggestion-accept").click()
    expect(page.get_by_role("heading", level=1)).to_have_text(f"Dip {viewport}")
    after = v.api("GET", f"/api/studio/drafts/{draft}/flow").json()["document"]
    assert "slow" in [b["id"] for b in after["blocks"]]
    page.get_by_role("button", name="Undo").first.click()
    expect(page.get_by_role("button", name="Undo").first).to_be_disabled()
    back = v.api("GET", f"/api/studio/drafts/{draft}/flow").json()["document"]
    assert "slow" not in [b["id"] for b in back["blocks"]]


def test_an_idea_no_block_can_do_is_named(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.go(f"/studio/suggestion/{_missing(v)}")
    expect(page.get_by_role("heading", level=1)).to_have_text("No block can do this yet")
    expect(page.locator("#suggestion-accept")).to_have_count(0)
    v.check_page("studio-suggestion-missing")


def test_a_copy_reaches_another_member(browse, stack, viewport):
    sender: Visit = browse(stack.trader)
    draft = _draft(sender, f"Shared {viewport}")
    link = _made(sender, f"/api/studio/drafts/{draft}/copies", notes=False)["path"]
    other: Visit = browse(stack.admin)
    page = other.go(link)
    expect(page.locator("main")).to_contain_text("Built by another member")
    other.check_page("studio-copy")
    other.check_touch_targets("studio-copy")
    page.locator("#copy-take").click()
    expect(page.get_by_role("heading", level=1)).to_have_text(f"Shared {viewport}")
    assert draft not in page.url


@pytest.mark.skipif(not SHOTS, reason="set STONKS_E2E_SHOTS to a folder to save the shots")
@pytest.mark.parametrize("viewport", ["desktop"], indirect=True)
def test_shots_of_suggestions_for_a_design_review(browse, stack, viewport):
    out = Path(str(SHOTS))
    out.mkdir(parents=True, exist_ok=True)
    sender: Visit = browse(stack.admin)
    sent = _draft(sender, "Dip in strong stocks")
    link = _made(sender, f"/api/studio/drafts/{sent}/copies", notes=False)["path"]
    v: Visit = browse(stack.trader)
    page = v.page
    draft = _draft(v, "Buy the dip")
    pages = {
        "suggestion": f"/studio/suggestion/{_suggest(v, draft)}",
        "missing": f"/studio/suggestion/{_missing(v)}",
        "draft": f"/studio/{draft}",
        "copy": link,
        "list": "/studio",
    }
    for language in ("en", "el"):
        for scheme in ("light", "dark"):
            page.evaluate(
                "([l, s]) => { localStorage.setItem('stonks.language', l);"
                " localStorage.setItem('stonks.theme', s); }",
                [language, scheme],
            )
            for width in WIDTHS:
                page.set_viewport_size({"width": width, "height": 900})
                for name, path in pages.items():
                    v.go(path)
                    page.wait_for_load_state("networkidle")
                    page.wait_for_timeout(500)
                    fits = "document.documentElement.scrollWidth <= innerWidth"
                    assert page.evaluate(fits), f"{name} {language} {width} scrolls sideways"
                    page.screenshot(
                        path=out / f"{name}-{language}-{scheme}-{width}.png", full_page=True
                    )
