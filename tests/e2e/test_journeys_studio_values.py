"""Block values in the Studio (REQ-FLOW-LIVE-1, -2, -12): after a draft opens,
every block shows what it says for one stock up to one day, the line above
says how many names the counts cover, and a limit moves on its chart with
the arrow keys and is saved as one change.

With ``STONKS_E2E_SHOTS=<folder>`` it also saves the Build tab at 375, 768
and 1440 px, light and dark, in English and Greek, for a design review.
"""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import Visit
from tests.e2e.flow_steps import show, step

pytestmark = pytest.mark.e2e

SHOTS = os.environ.get("STONKS_E2E_SHOTS")
WIDTHS = (375, 768, 1440)


def _draft(v: Visit, name: str) -> str:
    templates = v.api("GET", "/api/studio/templates").json()
    spec = next(t["spec"] for t in templates if t["id"].startswith("rsi"))
    made = v.api("POST", "/api/studio/drafts", data={"name": name, "kind": "rule", "spec": spec})
    assert made.ok, made.text()
    draft_id = made.json()["id"]
    v.go(f"/studio/{draft_id}")
    expect(v.page.get_by_role("heading", level=1)).to_have_text(name)
    return draft_id


def _company_draft(v: Visit, name: str) -> str:
    """A strategy that buys on a company figure: profit for the price."""
    over = {
        "type": "compare",
        "left": {"type": "indicator", "id": "ey"},
        "op": ">",
        "right": {"type": "constant", "value": 0.05},
    }
    spec = {
        "version": 1,
        "indicators": [{"id": "ey", "kind": "earnings_yield"}],
        "entry": over,
        "rank": {"by": "ey"},
    }
    made = v.api("POST", "/api/studio/drafts", data={"name": name, "kind": "rule", "spec": spec})
    assert made.ok, made.text()
    v.go(f"/studio/{made.json()['id']}")
    expect(v.page.get_by_role("heading", level=1)).to_have_text(name)
    return str(made.json()["id"])


def _values_ready(page: Page) -> None:
    strip = page.locator("app-values-strip")
    expect(strip).to_contain_text(
        re.compile(r"Showing \d+ of \d+ stocks|Φαίνονται"), timeout=30_000
    )


def test_every_block_shows_its_value_and_a_limit_moves_on_its_chart(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    draft_id = _draft(v, f"Values {viewport}")
    _values_ready(page)
    if viewport == "desktop":
        show(page, "Steps")
    values = page.locator("app-flow-steps app-block-value:not(.empty)")
    expect(values.first).to_be_visible()
    assert values.count() >= 3
    v.check_page("studio-values")

    step(page, "Buy when").click()
    # The limit line, not the day slider above the blocks.
    line = page.locator("app-limit-line").get_by_role("slider").first
    expect(line).to_be_visible()
    before = line.get_attribute("aria-valuenow")
    edits = re.compile(rf"/api/studio/drafts/{draft_id}/flow/edits$")
    with page.expect_response(lambda r: edits.search(r.url) is not None and r.ok):
        line.focus()
        line.press("ArrowUp")
    expect(line).not_to_have_attribute("aria-valuenow", before or "", timeout=10_000)
    expect(page.locator("app-limit-line .say").first).to_contain_text("of the days shown")
    # The minus and the plus move the limit too, and stay in view (REQ-FLOW-PHONE-4).
    raise_it = page.get_by_role("button", name=re.compile(r"^Raise the limit of"))
    expect(raise_it.first).to_be_visible()
    # Three quick presses move it three steps, and the button keeps the focus
    # while the values update (REQ-FLOW-A11Y-4).
    shown = line.get_attribute("aria-valuenow") or "nan"
    start = float(shown)
    raise_it.first.press("Enter")
    # The page draws the new limit a frame later, so wait for it to be drawn.
    expect(line).not_to_have_attribute("aria-valuenow", shown)
    one_step = float(line.get_attribute("aria-valuenow") or "nan") - start
    assert one_step > 0
    raise_it.first.press("Enter")
    page.wait_for_timeout(300)
    page.keyboard.press("Enter")
    expect(raise_it.first).to_be_focused()
    page.wait_for_timeout(1200)
    expect(raise_it.first).to_be_focused()
    three_steps = pytest.approx(3 * one_step, rel=1e-6)
    deadline = time.monotonic() + 10
    while True:
        moved = float(line.get_attribute("aria-valuenow") or "nan") - start
        if moved == three_steps or time.monotonic() > deadline:
            break
        page.wait_for_timeout(100)
    assert moved == three_steps
    if v.phone:
        page.locator("app-sheet").get_by_role("button", name="Close").click()


@pytest.mark.parametrize("viewport", ["phone"], indirect=True)
def test_the_limit_stays_above_the_keyboard_while_a_number_is_typed(browse, stack, viewport):
    """REQ-FLOW-PHONE-4: the chart, its line, the minus and the plus and the
    count stay in view while the conditions scroll and the keyboard is open."""
    v: Visit = browse(stack.trader)
    page = v.page
    _draft(v, "Above the keyboard")
    _values_ready(page)
    step(page, "Buy when").click()
    limit = page.locator("app-limit-line").first
    expect(limit.locator(".count")).to_be_visible()
    number = page.get_by_label(re.compile(r"^Number on the right of condition 1")).first
    sheet = page.locator("app-sheet dialog[open]")
    pinned = {
        "chart": limit.locator(".plot"),
        "minus": limit.get_by_role("button").nth(0),
        "plus": limit.get_by_role("button").nth(1),
        "count": limit.locator(".count"),
    }

    def in_view(height: float) -> None:
        """Bring the number typed into right under the pinned limit, then look."""
        sheet.evaluate(
            "(el, [n, l]) => el.scrollBy(0, n.getBoundingClientRect().top - l - 8)",
            [number.element_handle(), limit.bounding_box()["height"]],
        )
        for name, part in {**pinned, "number": number}.items():
            box = part.bounding_box()
            assert box is not None, name
            assert box["y"] >= 0, (name, height, box)
            assert box["y"] + box["height"] <= height, (name, height, box)

    # A short phone, so the conditions scroll under the limit.
    page.set_viewport_size({"width": 375, "height": 520})
    in_view(520)

    # A browser without a screen keyboard: say the visible part got shorter.
    page.set_viewport_size({"width": 375, "height": 667})
    number.focus()
    page.evaluate(
        """(h) => {
          Object.defineProperty(window.visualViewport, 'height', { value: h, configurable: true });
          window.visualViewport.dispatchEvent(new Event('resize'));
        }""",
        400,
    )
    expect(sheet).to_have_js_property("clientHeight", 400)
    in_view(400)


def test_a_company_figure_has_a_value_a_chart_and_a_limit_line(browse, stack, viewport):
    """REQ-FLOW-LIVE-13: a company figure shows like any other measure, with
    the reports out by each day, and says when no report was out."""
    v: Visit = browse(stack.trader)
    page = v.page
    _company_draft(v, f"Profit {viewport}")
    _values_ready(page)
    if viewport == "desktop":
        show(page, "Steps")
    stock = page.locator("app-values-strip select")
    stock.select_option("AAA.US")
    block = page.locator("app-flow-steps .step-main", has_text="Profit for the price").first
    said = block.locator("app-block-value")
    expect(said.locator(".said")).to_have_text(re.compile(r"^0\.0\d+$"), timeout=30_000)
    expect(said.locator("svg.trace path")).to_have_count(1)
    stock.select_option("CCC.US")
    expect(said).to_contain_text("Not published yet", timeout=30_000)
    v.check_page("studio-company-figure")
    stock.select_option("BBB.US")
    expect(said.locator(".said")).to_have_text(re.compile(r"^0\.\d+$"), timeout=30_000)
    step(page, "Buy when").click()
    expect(page.locator("app-limit-line .say").first).to_contain_text("of the days shown")
    expect(page.locator("app-limit-line .count").first).to_contain_text(
        re.compile(r"of \d stocks, [1-9] not known")
    )
    if v.phone:
        page.locator("app-sheet").get_by_role("button", name="Close").click()


def test_the_strategy_reads_in_words_and_says_when_it_trades(browse, stack, viewport):
    """REQ-FLOW-STEP-3, REQ-FLOW-TIME-5, REQ-FLOW-PHONE-2, REQ-FLOW-PHONE-3."""
    v: Visit = browse(stack.trader)
    page = v.page
    _draft(v, f"Words {viewport}")
    _values_ready(page)
    expect(
        page.get_by_text("Decides after the close, trades at the next open.").first
    ).to_be_visible()
    show(page, "In words")
    said = page.locator("app-flow-words .said").filter(has_text="Buy when.")
    expect(said).to_be_visible()
    said.click()
    expect(page.locator("app-block-form .form-title")).to_contain_text("Buy when")
    v.check_page("studio-in-words")
    if v.phone:
        page.locator("app-sheet").get_by_role("button", name="Close").click()
        # The day steps by one trading day with a thumb.
        back = page.get_by_role("button", name="One trading day back")
        day = page.locator("app-values-strip input[type=date]")
        before = day.input_value()
        back.click()
        expect(day).not_to_have_value(before, timeout=30_000)
        # The phone map is for reading, and says where to edit.
        page.get_by_role("radiogroup", name="Show the strategy as").get_by_role(
            "radio", name="Map", exact=True
        ).click()
        expect(page.get_by_text("This map is for reading.")).to_be_visible()
        page.get_by_role("button", name="Edit in steps").click()
        expect(page.locator("app-flow-steps .step-main").first).to_be_visible()


@pytest.mark.skipif(not SHOTS, reason="set STONKS_E2E_SHOTS to a folder to save the shots")
@pytest.mark.parametrize("viewport", ["desktop"], indirect=True)
@pytest.mark.parametrize("kind", ["values", "company"])
def test_shots_of_the_values_for_a_design_review(browse, stack, viewport, kind):
    out = Path(str(SHOTS))
    out.mkdir(parents=True, exist_ok=True)
    v: Visit = browse(stack.trader)
    page = v.page
    draft_id = (_draft if kind == "values" else _company_draft)(v, "Values review")
    _values_ready(page)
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
                page.wait_for_timeout(400)
                page.screenshot(
                    path=str(out / f"{kind}-{width}-{scheme}-{language}.png"), full_page=True
                )
                if width == 1440:
                    page.locator('[data-block="buy"]').first.click()
                    page.wait_for_timeout(400)
                    page.screenshot(path=str(out / f"{kind}-form-{width}-{scheme}-{language}.png"))
                else:
                    # The phone's sheet keeps the chart, the line and minus and plus in view.
                    page.locator('app-flow-steps [data-block="buy"]').click()
                    page.wait_for_timeout(600)
                    page.screenshot(path=str(out / f"{kind}-sheet-{width}-{scheme}-{language}.png"))
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(300)
                # In words, then the map (for reading on a phone).
                page.locator("app-flow-build app-segmented").get_by_role("radio").nth(2).click()
                page.wait_for_timeout(500)
                page.screenshot(
                    path=str(out / f"{kind}-words-{width}-{scheme}-{language}.png"), full_page=True
                )
                page.locator("app-flow-build app-segmented").get_by_role("radio").nth(0).click()
                page.wait_for_timeout(1200)
                page.screenshot(
                    path=str(out / f"{kind}-map-{width}-{scheme}-{language}.png"), full_page=True
                )
                page.locator("app-flow-build app-segmented").get_by_role("radio").nth(1).click()
                page.wait_for_timeout(300)
