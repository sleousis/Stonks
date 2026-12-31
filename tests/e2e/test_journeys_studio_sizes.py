"""A strategy that sizes its own positions, and a pair, drawn in the Studio
(REQ-FLOW-BLOCK-8, -10, -11).

With ``STONKS_E2E_SHOTS=<folder>`` it also saves the page at 375, 768 and
1440 px, light and dark, in English and Greek, for a design review.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import Visit
from tests.e2e.flow_steps import show, step
from tests.e2e.test_journeys_studio_engine import WIDTHS, _values_ready

pytestmark = pytest.mark.e2e

SHOTS = os.environ.get("STONKS_E2E_SHOTS")


def _sized(kind: str) -> dict[str, Any]:
    return {
        "blocks": [
            {"id": "names", "kind": "names.daily_run"},
            {"id": "next", "kind": "measure.forecast", "in": {"prices": "names"}},
            {"id": "close", "kind": "measure.close", "in": {"prices": "names"}},
            {
                "id": "buy",
                "kind": "decide.when",
                "set": {"is": ["close", ">", 0]},
                "in": {"close": "close"},
            },
            {
                "id": "hold",
                "kind": "decide.hold",
                "set": {"stop_loss": 0.08},
                "in": {"names": "names", "buy": "buy", "rank": "next"},
            },
            {"id": "size", "kind": kind, "in": {"picks": "hold"}},
            {"id": "out", "kind": "targets", "in": {"weights": "size"}},
        ]
    }


def _pair() -> dict[str, Any]:
    return {
        "blocks": [
            {"id": "names", "kind": "names.typed", "set": {"tickers": ["AAPL.US", "MSFT.US"]}},
            {
                "id": "pair",
                "kind": "decide.pairs",
                "set": {"also_short": True},
                "in": {"names": "names"},
            },
            {"id": "size", "kind": "size.equal", "in": {"picks": "pair"}},
            {"id": "out", "kind": "targets", "in": {"weights": "size"}},
        ]
    }


def _draft(v: Visit, name: str, flow: dict[str, Any]) -> str:
    made = v.api("POST", "/api/studio/drafts", data={"name": name, "kind": "rule", "flow": flow})
    assert made.ok, made.text()
    draft_id = str(made.json()["id"])
    v.go(f"/studio/{draft_id}")
    expect(v.page.get_by_role("heading", level=1)).to_have_text(name)
    return draft_id


def _open(page: Page, name: str, viewport: str) -> None:
    _values_ready(page)
    if viewport == "desktop":
        show(page, "Steps")
    step(page, name).click()


def test_a_person_picks_how_the_money_is_split(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    _draft(v, f"Sizes {viewport}", _sized("size.equal"))
    _open(page, "Equal parts", viewport)
    form = page.locator("app-block-form")
    form.get_by_label("How to split the money").select_option("size.volatility")
    expect(form.locator(".form-title")).to_have_text("By how much it swings")
    # The settings stay open on the same block, with what each stock takes.
    expect(form.locator(".sizes .size").first).to_be_visible(timeout=30_000)
    expect(form.locator(".problem")).to_have_count(0)
    v.check_page("studio-sizes")


def test_a_pair_says_when_it_trades(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    _draft(v, f"Pair {viewport}", _pair())
    _open(page, "Pairs", viewport)
    form = page.locator("app-block-form")
    expect(form).to_contain_text("It also sells the other one short.")
    expect(form.locator(".problem")).to_have_count(0)
    v.check_page("studio-pair")


@pytest.mark.skipif(not SHOTS, reason="set STONKS_E2E_SHOTS to a folder to save the shots")
@pytest.mark.parametrize("viewport", ["desktop"], indirect=True)
def test_shots_of_sizes_for_a_design_review(browse, stack, viewport):
    out = Path(str(SHOTS))
    out.mkdir(parents=True, exist_ok=True)
    v: Visit = browse(stack.trader)
    page = v.page
    drafts = {
        "sizes": (_draft(v, "Sizes review", _sized("size.volatility")), "size"),
        "pair": (_draft(v, "Pair review", _pair()), "pair"),
        "forecast": (_draft(v, "Forecast review", _sized("size.stop")), "next"),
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
                for name, (draft_id, block) in drafts.items():
                    v.go(f"/studio/{draft_id}")
                    _values_ready(page)
                    page.locator("app-flow-build app-segmented").get_by_role("radio").nth(1).click()
                    page.locator(f'app-flow-steps [data-block="{block}"]').click()
                    page.wait_for_timeout(600)
                    page.screenshot(path=out / f"{name}-{language}-{scheme}-{width}.png")
