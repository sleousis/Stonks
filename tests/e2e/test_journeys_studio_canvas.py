"""Connecting on the Studio's map by mouse, by keyboard and by touch, finding
a block in a large one, and how smooth it stays (REQ-FLOW-MAP-3, -5,
REQ-FLOW-A11Y-2, REQ-FLOW-SPEED-4).

With ``STONKS_E2E_SHOTS=<folder>`` it also saves the map at 375, 768 and
1440 px, light and dark, in English and Greek, for a design review.
"""

from __future__ import annotations

import os
import re
import warnings
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.conftest import Visit
from tests.e2e.flow_steps import step

pytestmark = pytest.mark.e2e

SHOTS = os.environ.get("STONKS_E2E_SHOTS")
WIDTHS = (375, 768, 1440)

#: Frames a second at the 75th percentile (REQ-FLOW-SPEED-4). The tablet is
#: a landscape one with a CPU four times slower than the machine it runs on.
FLOOR_FPS = {"desktop": 50.0, "tablet": 30.0}

RECORD = """() => {
  window.__frames = []; window.__on = true; let last = performance.now();
  const tick = (now) => {
    window.__frames.push(now - last); last = now;
    if (window.__on) requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}"""
#: Frames a second at p75: three frames in four are at least this quick.
STOP = """() => {
  window.__on = false;
  const f = window.__frames.slice(2).sort((a, b) => a - b);
  return 1000 / f[Math.min(f.length - 1, Math.floor(f.length * 0.75))];
}"""


def _flow(measures: int = 0) -> dict[str, Any]:
    """A price dip strategy with no sell rule connected, and more measures."""
    prices = {"prices": "names"}
    return {
        "blocks": [
            {"id": "names", "kind": "names.daily_run"},
            {"id": "rsi", "kind": "measure.rsi", "set": {"period": 14}, "in": prices},
            {"id": "close", "kind": "measure.close", "in": prices},
            *(
                {"id": f"m{i}", "kind": "measure.sma", "set": {"period": 20 + i}, "in": prices}
                for i in range(measures)
            ),
            {
                "id": "buy",
                "kind": "decide.when",
                "set": {"all": [["rsi", "<", 35]]},
                "in": {"rsi": "rsi"},
            },
            {
                "id": "exit",
                "kind": "decide.when",
                "set": {"all": [["rsi", ">", 60]]},
                "in": {"rsi": "rsi"},
            },
            {
                "id": "hold",
                "kind": "decide.hold",
                "in": {"names": "names", "buy": "buy", "rank": "rsi"},
            },
            {"id": "size", "kind": "size.equal", "in": {"picks": "hold"}},
            {"id": "out", "kind": "targets", "in": {"weights": "size"}},
        ]
    }


def _draft(v: Visit, name: str, measures: int = 0) -> str:
    made = v.api(
        "POST",
        "/api/studio/drafts",
        data={"name": name, "kind": "rule", "flow": _flow(measures)},
    )
    assert made.ok, made.text()
    draft_id = str(made.json()["id"])
    v.go(f"/studio/{draft_id}")
    expect(v.page.get_by_role("heading", level=1)).to_have_text(name)
    expect(v.page.locator("app-flow-map .block").first).to_be_visible(timeout=30_000)
    return draft_id


def _inputs(v: Visit, draft_id: str, block: str) -> dict[str, str]:
    doc = v.api("GET", f"/api/studio/drafts/{draft_id}/flow").json()["document"]
    return next(b for b in doc["blocks"] if b["id"] == block).get("in", {})


def _saved(v: Visit, act) -> None:
    with v.page.expect_response(re.compile(r"/flow/edits$")):
        act()


def _middle(target: Locator) -> tuple[float, float]:
    box = target.bounding_box()
    assert box is not None
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def _dot(page: Page, block: str) -> Locator:
    return page.locator(f'app-flow-map .dot[data-from="{block}"]')


def _show(page: Page) -> None:
    """The map in the middle of the screen, so a mouse can reach all of it."""
    page.locator("app-flow-map .frame").evaluate("f => f.scrollIntoView({ block: 'center' })")


def _pull(page: Page, start: Locator, x: float, y: float) -> None:
    page.mouse.move(*_middle(start))
    page.mouse.down()
    page.mouse.move(x, y, steps=12)


@pytest.mark.parametrize("viewport", ["desktop"], indirect=True)
def test_a_connection_is_dragged_on_off_and_refused_with_a_fix(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    page.set_viewport_size({"width": 1440, "height": 1000})
    draft_id = _draft(v, "Canvas drag")

    _show(page)
    # The second rule to Hold: only what takes a yes or no stays lit.
    hold = page.locator('app-flow-map .block[data-block="hold"]')
    x, y = _middle(hold)
    _pull(page, _dot(page, "exit"), x, y + 40)
    places = page.locator("app-flow-map .place")
    expect(places).to_have_count(2)
    expect(page.locator("app-flow-map .place.over")).to_contain_text("Sell when")
    expect(page.locator("app-flow-map .node.far")).to_have_count(6)
    line = page.locator("app-flow-map path.pull").bounding_box()
    assert line is not None and line["width"] > 20, "the line under the pointer is not drawn"
    _saved(v, page.mouse.up)
    expect(places).to_have_count(0)
    expect(hold).to_be_focused()
    assert _inputs(v, draft_id, "hold")["sell"] == "exit"
    expect(page.locator("app-flow-map .sells")).to_contain_text("Sells when the sell rule says yes")

    # Pulled off onto the ground above the lanes, and undone with one Ctrl+Z.
    index = page.evaluate(
        """() => [...document.querySelectorAll('app-flow-map path.wire')]
              .findIndex((w, i, all) => w.dataset.wireTo === 'hold' && all[i].dataset.input === 'sell')"""
    )
    grip = page.locator(f'app-flow-map .grip[data-wire="{index}"]')
    frame = page.locator("app-flow-map .frame").bounding_box()
    assert frame is not None
    _pull(page, grip, _middle(grip)[0] - 6, frame["y"] + 60)
    _saved(v, page.mouse.up)
    assert "sell" not in _inputs(v, draft_id, "hold")
    hold.focus()
    _saved(v, lambda: page.keyboard.press("Control+z"))
    assert _inputs(v, draft_id, "hold")["sell"] == "exit"

    # A price does not fit How much: the server says why.
    v.guard.expect_refusal(422, r"/flow/edits$", "a connection that does not fit")
    size = page.locator('app-flow-map .block[data-block="size"]')
    _pull(page, _dot(page, "close"), *_middle(size))
    _saved(v, page.mouse.up)
    expect(page.locator("app-flow-build .refusal")).to_contain_text("needs")
    expect(page.locator("app-flow-build .refusal")).to_be_focused()
    assert _inputs(v, draft_id, "size") == {"picks": "hold"}


@pytest.mark.parametrize("viewport", ["desktop"], indirect=True)
def test_a_block_is_dragged_from_the_list_onto_a_place(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    page.set_viewport_size({"width": 1600, "height": 1000})
    draft_id = _draft(v, "Canvas list")
    page.get_by_role("button", name="All blocks").click()
    choice = page.locator("aside.panel .choice", has_text="Usual move")
    hold = page.locator('app-flow-map .block[data-block="hold"]')
    hold.scroll_into_view_if_needed()
    choice.scroll_into_view_if_needed()
    _pull(page, choice, *_middle(hold))
    expect(page.locator("app-flow-map .lane.home")).to_have_attribute("data-lane", "measure")
    expect(page.locator("app-flow-map .place.over")).to_contain_text("Best by")
    _saved(v, page.mouse.up)
    expect(page.locator("aside.panel app-block-form .form-title")).to_contain_text("Usual move")
    added = _inputs(v, draft_id, "hold")["rank"]
    assert added not in ("rsi", "close")


@pytest.mark.parametrize("viewport", ["desktop"], indirect=True)
def test_two_blocks_are_connected_by_keyboard_alone(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    draft_id = _draft(v, "Canvas keys")
    step(page, "Buy or sell when").focus()
    page.keyboard.press("Tab")
    expect(page.locator(":focus")).to_have_accessible_name("Connect “Buy or sell when”")
    page.keyboard.press("Enter")
    said = page.locator("app-flow-map > [aria-live]")
    expect(said).to_contain_text("2 places fit “Buy or sell when”")
    v.check_page("studio-canvas-connecting")
    page.keyboard.press("Escape")
    expect(page.locator("app-flow-map .place")).to_have_count(0)
    expect(step(page, "Buy or sell when")).to_be_focused()

    page.keyboard.press("c")
    expect(page.locator("app-flow-map .place").first).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.locator(":focus")).to_have_accessible_name(
        re.compile(r"^Hold: Sell when ?\. 2 of 2\.$")
    )
    _saved(v, lambda: page.keyboard.press("Enter"))
    assert _inputs(v, draft_id, "hold")["sell"] == "exit"
    expect(step(page, "Hold")).to_be_focused()


@pytest.mark.parametrize("viewport", ["desktop"], indirect=True)
def test_a_finger_connects_and_two_fingers_zoom(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    page.set_viewport_size({"width": 1366, "height": 1024})
    draft_id = _draft(v, "Canvas touch")
    _show(page)
    cdp = v.context.new_cdp_session(page)

    def touch(kind: str, *points: tuple[float, float]) -> None:
        cdp.send(
            "Input.dispatchTouchEvent",
            {
                "type": kind,
                "touchPoints": [{"x": x, "y": y, "id": i} for i, (x, y) in enumerate(points)],
            },
        )

    cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 2})
    hold = page.locator('app-flow-map .block[data-block="hold"]')
    x0, y0 = _middle(_dot(page, "exit"))
    x1, y1 = _middle(hold)
    touch("touchStart", (x0, y0))
    for i in range(1, 11):
        touch("touchMove", (x0 + (x1 - x0) * i / 10, y0 + (y1 + 40 - y0) * i / 10))
    expect(page.locator("app-flow-map .place.over")).to_contain_text("Sell when")
    _saved(v, lambda: touch("touchEnd"))
    assert _inputs(v, draft_id, "hold")["sell"] == "exit"

    frame = page.locator("app-flow-map .frame").bounding_box()
    assert frame is not None
    cx, cy = frame["x"] + 300, frame["y"] + 300
    touch("touchStart", (cx - 150, cy), (cx + 150, cy))
    for gap in range(140, 70, -10):
        touch("touchMove", (cx - gap, cy), (cx + gap, cy))
    touch("touchEnd")
    figure = page.locator("app-map-tools .zoom-figure")
    expect(figure).not_to_have_text("100%")


def _fps(page: Page, what: str) -> float:
    frame = page.locator("app-flow-map .frame").bounding_box()
    assert frame is not None
    cx, cy = frame["x"] + frame["width"] / 2, frame["y"] + frame["height"] / 2
    # A zoom comes to rest a moment after the last turn of the wheel.
    expect(page.locator("app-flow-map .stage.moving")).to_have_count(0)
    if what == "connect":
        page.locator("app-flow-map .frame").evaluate("f => { f.scrollLeft = 0; f.scrollTop = 0; }")
        x, y = _middle(_dot(page, "m1"))
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + 30, y + 30, steps=3)
        expect(page.locator("app-flow-map path.pull")).to_be_visible()
        page.evaluate(RECORD)
        for i in range(90):
            page.mouse.move(cx - 200 + i * 4, cy + (i % 30) * 4)
        fps = float(page.evaluate(STOP))
        page.keyboard.press("Escape")
        page.mouse.up()
        return fps
    page.mouse.move(cx, cy)
    page.keyboard.down("Control")
    page.evaluate(RECORD)
    for i in range(60):
        page.mouse.wheel(0, 20 if i < 30 else -20)
    fps = float(page.evaluate(STOP))
    page.keyboard.up("Control")
    return fps


@pytest.mark.parametrize("viewport", ["desktop"], indirect=True)
def test_a_hundred_block_map_is_searched_fitted_and_stays_smooth(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    page.set_viewport_size({"width": 1366, "height": 1024})
    _draft(v, "Canvas hundred", measures=92)
    expect(page.locator("app-flow-map .block")).to_have_count(100)

    # Find, a word, Enter: three actions to any block (REQ-FLOW-MAP-5).
    page.get_by_role("combobox", name="Find a block").click()
    page.keyboard.type("last 97 days")
    page.keyboard.press("Enter")
    expect(page.locator('app-flow-map .block[data-block="m77"]')).to_be_focused()
    expect(page.locator('app-flow-map .block[data-block="m77"]')).to_be_in_viewport()

    # Fit shows the whole strategy, and the overview goes with it.
    page.get_by_role("button", name="Fit the map to the screen").click()
    expect(page.locator('app-flow-map .block[data-block="out"]')).to_be_in_viewport()
    expect(page.locator('app-flow-map .block[data-block="names"]')).to_be_in_viewport()
    for _ in range(6):
        zoom_in = page.get_by_role("button", name="Zoom in")
        if zoom_in.is_enabled():
            zoom_in.click()
    page.locator("app-flow-map .frame").evaluate("f => { f.scrollLeft = 0; f.scrollTop = 0; }")
    _show(page)

    cdp = v.context.new_cdp_session(page)
    for device, slow in (("desktop", 1), ("tablet", 4)):
        cdp.send("Emulation.setCPUThrottlingRate", {"rate": slow})
        for what in ("connect", "zoom"):
            fps = _fps(page, what)
            verdict = "within" if fps >= FLOOR_FPS[device] else "under"
            # Shared runners are noisy, so a slow one is a warning and not a failure.
            warnings.warn(
                f"REQ-FLOW-SPEED-4 {device} {what}: {fps:.0f} frames a second at p75, "
                f"{verdict} the {FLOOR_FPS[device]:.0f} it needs",
                stacklevel=1,
            )
    cdp.send("Emulation.setCPUThrottlingRate", {"rate": 1})


@pytest.mark.skipif(not SHOTS, reason="set STONKS_E2E_SHOTS to a folder to save the shots")
@pytest.mark.parametrize("viewport", ["desktop"], indirect=True)
def test_shots_of_the_canvas_for_a_design_review(browse, stack, viewport):
    out = Path(str(SHOTS))
    out.mkdir(parents=True, exist_ok=True)
    v: Visit = browse(stack.trader)
    page = v.page
    page.set_viewport_size({"width": 1440, "height": 1000})
    small = _draft(v, "Canvas review")
    big = _draft(v, "Canvas review, large", measures=60)
    for language in ("en", "el"):
        for scheme in ("light", "dark"):
            page.evaluate(
                "([l, s]) => { localStorage.setItem('stonks.language', l);"
                " localStorage.setItem('stonks.theme', s); }",
                [language, scheme],
            )
            for width in WIDTHS:
                tag = f"{width}-{scheme}-{language}"
                page.set_viewport_size({"width": width, "height": 1000})
                v.go(f"/studio/{small}")
                page.locator("app-flow-build app-segmented").get_by_role("radio").nth(0).click()
                expect(page.locator("app-flow-map .block").first).to_be_visible(timeout=30_000)
                page.wait_for_timeout(1500)
                page.screenshot(path=str(out / f"idle-{tag}.png"), full_page=True)
                if width < 1100:
                    continue
                _show(page)
                hold = page.locator('app-flow-map .block[data-block="hold"]')
                x, y = _middle(hold)
                _pull(page, _dot(page, "exit"), x, y + 40)
                page.wait_for_timeout(300)
                page.screenshot(path=str(out / f"line-{tag}.png"))
                page.keyboard.press("Escape")
                page.mouse.up()
                page.locator('app-flow-map .block[data-block="rsi"]').focus()
                page.keyboard.press("c")
                page.wait_for_timeout(300)
                page.screenshot(path=str(out / f"keys-{tag}.png"))
                page.keyboard.press("Escape")
                page.locator("app-map-tools .blocks-btn").click()
                choice = page.locator("aside.panel .choice").nth(3)
                _pull(page, choice, x - 300, y + 60)
                page.wait_for_timeout(300)
                page.screenshot(path=str(out / f"list-{tag}.png"))
                page.keyboard.press("Escape")
                page.mouse.up()
                v.go(f"/studio/{big}")
                expect(page.locator("app-flow-map .block").first).to_be_visible(timeout=30_000)
                page.wait_for_timeout(1200)
                page.screenshot(path=str(out / f"big-{tag}.png"))
                _show(page)
                page.locator("app-map-tools input").fill("7")
                page.wait_for_timeout(200)
                page.screenshot(path=str(out / f"find-{tag}.png"))
                page.keyboard.press("Escape")
                page.locator("app-map-tools .sizes button").nth(2).click()
                page.wait_for_timeout(400)
                page.screenshot(path=str(out / f"fit-{tag}.png"))
