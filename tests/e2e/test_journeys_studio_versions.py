"""Versions of a strategy, a strategy as a file, and its final check
(REQ-FLOW-VER-1, -3, REQ-FLOW-SHARE-1, -3, REQ-FLOW-HONEST-8, -9).

The stack is this module's own: the lockbox is on and the synthetic market
ends six months ago, so there are prices on both sides of the practice end.

With ``STONKS_E2E_SHOTS=<folder>`` it also saves each new part at 375, 768
and 1440 px, light and dark, in English and Greek, for a design review.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import Visit, serve_stack
from tests.e2e.fake_market import last_business_day
from tests.e2e.stack import Stack

pytestmark = pytest.mark.e2e

SHOTS = os.environ.get("STONKS_E2E_SHOTS")
WIDTHS = (375, 768, 1440)
JOB_TIMEOUT = 300_000
NAMES = ["AAA.US", "BBB.US", "CCC.US"]
WHY = "Slow money keeps buying what already rises, and late sellers pay for it."


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    market_end = last_business_day(datetime.now(UTC).date() - timedelta(days=182))
    yield from serve_stack(tmp_path_factory, "versions", market_end=market_end, lockbox_months=12)


def _flow(fast: int = 5) -> dict[str, Any]:
    return {
        "hypothesis": WHY,
        "description": "Idea from a book on trends",
        "blocks": [
            {"id": "names", "kind": "names.typed", "set": {"tickers": NAMES}},
            {
                "id": "fast",
                "kind": "measure.sma",
                "set": {"period": fast},
                "in": {"prices": "names"},
            },
            {"id": "slow", "kind": "measure.sma", "set": {"period": 20}, "in": {"prices": "names"}},
            {
                "id": "buy",
                "kind": "decide.when",
                "set": {"is": ["fast", ">", "slow"]},
                "in": {"fast": "fast", "slow": "slow"},
            },
            {
                "id": "hold",
                "kind": "decide.hold",
                "set": {"sell_when_buy_stops": True},
                "in": {"names": "names", "buy": "buy", "rank": "fast"},
            },
            {"id": "size", "kind": "size.equal", "in": {"picks": "hold"}},
            {"id": "out", "kind": "targets", "in": {"weights": "size"}},
        ],
    }


def _draft(v: Visit, name: str, fast: int = 5) -> str:
    body = {"name": name, "kind": "rule", "flow": _flow(fast)}
    made = v.api("POST", "/api/studio/drafts", data=body)
    assert made.ok, made.text()
    return str(made.json()["id"])


def _edit(v: Visit, draft: str, *edits: dict[str, Any]) -> None:
    now = v.api("GET", f"/api/studio/drafts/{draft}/flow").json()
    sent = v.api(
        "POST",
        f"/api/studio/drafts/{draft}/flow/edits",
        data={"revision": now["revision"], "edits": list(edits)},
    )
    assert sent.ok, sent.text()


def _finish(page: Page, v: Visit, job: str) -> dict[str, Any]:
    for _ in range(JOB_TIMEOUT // 500):
        now = v.api("GET", f"/api/jobs/{job}").json()
        if now["status"] in ("succeeded", "failed", "cancelled", "interrupted"):
            assert now["status"] == "succeeded", now
            return now
        page.wait_for_timeout(500)
    raise AssertionError("the job did not end")


def _window(v: Visit) -> tuple[str, str]:
    kept = date.fromisoformat(v.api("GET", "/api/lab/lockbox").json()["start"])
    return (kept - timedelta(days=500)).isoformat(), (kept - timedelta(days=1)).isoformat()


def _run(page: Page, v: Visit, draft: str, kind: str, **body: Any) -> None:
    start, end = _window(v)
    sent = v.api(
        "POST",
        f"/api/studio/drafts/{draft}/{kind}",
        data={"universe": NAMES, "start": start, "end": end, **body},
    )
    assert sent.ok, sent.text()
    _finish(page, v, sent.json()["id"])


def _two_versions(page: Page, v: Visit, name: str, fast: int = 5) -> str:
    """The first version is tested, so the next change makes a new one."""
    draft = _draft(v, name, fast)
    _run(page, v, draft, "backtests")
    _edit(v, draft, {"op": "set_fields", "id": "slow", "set": {"period": 30}})
    _run(page, v, draft, "backtests")
    return draft


def test_versions_say_what_changed_and_stand_side_by_side(browse, stack: Stack, viewport):
    v = browse(stack.trader)
    page = v.page
    draft = _two_versions(page, v, f"Versions {viewport}", 5 if viewport == "phone" else 6)
    v.go(f"/studio/{draft}")
    page.locator("app-draft-history summary").click()
    rows = page.locator("app-draft-history .version")
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text("“Length” went from 20 to 30")
    expect(rows.nth(1)).to_contain_text("Tested")
    rows.nth(1).get_by_role("button", name="Compare version 1 with another").click()
    compared = rows.nth(1).locator("app-version-compare")
    expect(compared).to_contain_text("“Length” went from 20 to 30")
    figures = compared.get_by_role("row", name=re.compile("^Checks by then"))
    expect(figures.get_by_role("cell")).to_have_text(["1", "2"])
    v.check_page("studio-versions")
    v.guard.assert_clean()


def test_a_strategy_leaves_as_a_file_and_comes_back(browse, stack: Stack, viewport, tmp_path):
    v = browse(stack.trader)
    page = v.page
    draft = _draft(v, f"File {viewport}", 7)
    v.go(f"/studio/{draft}")
    page.locator("#draft-export-button").click()
    sheet = page.locator("app-draft-export")
    expect(sheet).to_contain_text("AAA.US, BBB.US, CCC.US")
    expect(sheet).to_contain_text(WHY)
    expect(sheet.locator("#export-notes")).not_to_be_checked()
    v.check_page("studio-export")
    with page.expect_download() as got:
        page.locator("#export-save").click()
    file = tmp_path / got.value.suggested_filename
    got.value.save_as(file)
    assert file.name.endswith(".stonks.json")
    held = file.read_text(encoding="utf-8")
    assert "Idea from a book" not in held and json.loads(held)["format"] == "stonks.strategy"

    v.go("/studio")
    page.locator("#studio-import").set_input_files(str(file))
    page.wait_for_url(re.compile(r"/studio/draft_(?!" + draft.removeprefix("draft_") + ")"))
    expect(page.get_by_role("heading", level=1)).to_contain_text(f"File {viewport}")
    v.go("/studio")
    page.locator("#studio-import").set_input_files(
        {"name": "x.json", "mimeType": "application/json", "buffer": b"[1]"}
    )
    expect(page.locator(".import-error")).to_contain_text("not a strategy file")
    v.guard.assert_clean()


def test_the_final_check_opens_once_and_answers_in_words(browse, stack: Stack, viewport):
    v = browse(stack.trader)
    page = v.page
    draft = _draft(v, f"Final {viewport}", 8 if viewport == "phone" else 9)
    v.go(f"/studio/{draft}?tab=test")
    final = page.locator("app-final-check")
    # Before the first lab run it is folded with the other tests (U-18), then it opens by itself.
    page.locator("app-draft-test details.others > summary").click()
    expect(final.locator(".waits li")).to_have_count(1)
    expect(final.locator(".waits")).to_contain_text("Standard lab run")
    final.get_by_role("button", name="Set up the lab run").click()
    expect(page.get_by_role("radio", name=re.compile("^Standard"))).to_be_checked()

    _run(page, v, draft, "lab-runs", preset="standard", budget=1)
    v.go(f"/studio/{draft}?tab=test")
    final.locator("#final-reason").fill("Before I put it on trial")
    v.check_page("studio-final-check")
    final.get_by_role("button", name="Open them once").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("There is no second time")
    dialog.get_by_role("button", name="Open them once").click()
    answer = final.locator(".answer")
    expect(answer).to_be_visible(timeout=JOB_TIMEOUT)
    expect(answer.get_by_role("heading")).to_have_text(
        re.compile("Worse than the practice years|About the same|Too little to tell")
    )
    expect(final.locator("#final-reason")).to_have_count(0)
    expect(final).to_contain_text("Your reason: Before I put it on trial")
    v.check_page("studio-final-answer")

    _edit(v, draft, {"op": "set_fields", "id": "slow", "set": {"period": 40}})
    v.go(f"/studio/{draft}?tab=test")
    expect(final).to_contain_text("Made after you looked")
    page.locator("#tab-build").click()
    page.locator("app-draft-history summary").click()
    expect(page.locator("app-draft-history .version").first).to_contain_text(
        "Made after you looked"
    )
    v.guard.assert_clean()


@pytest.mark.skipif(not SHOTS, reason="set STONKS_E2E_SHOTS to a folder to save the shots")
@pytest.mark.parametrize("viewport", ["desktop"], indirect=True)
def test_shots_of_versions_files_and_the_final_check(browse, stack: Stack, viewport):
    out = Path(str(SHOTS))
    out.mkdir(parents=True, exist_ok=True)
    v = browse(stack.trader)
    page = v.page
    draft = _two_versions(page, v, "Slow trend", 11)
    ready = _draft(v, "Ready trend", 12)
    _run(page, v, ready, "lab-runs", preset="standard", budget=1)
    done = _draft(v, "Checked trend", 13)
    _run(page, v, done, "lab-runs", preset="standard", budget=1)
    seen = v.api("GET", f"/api/studio/drafts/{done}/lockbox").json()
    opened = v.api(
        "POST",
        f"/api/studio/drafts/{done}/lockbox",
        data={"revision": seen["revision"], "reason": "Before I put it on trial"},
    )
    assert opened.ok, opened.text()
    _finish(page, v, opened.json()["id"])
    _edit(v, done, {"op": "set_fields", "id": "slow", "set": {"period": 40}})
    for language in ("en", "el"):
        for scheme in ("light", "dark"):
            page.evaluate(
                "([l, s]) => { localStorage.setItem('stonks.language', l);"
                " localStorage.setItem('stonks.theme', s); }",
                [language, scheme],
            )
            for width in WIDTHS:
                page.set_viewport_size({"width": width, "height": 900})
                tag = f"{width}-{scheme}-{language}"

                def shot(selector: str, name: str, tag: str = tag) -> None:
                    page.wait_for_timeout(500)
                    page.locator(selector).screenshot(path=str(out / f"{name}-{tag}.png"))

                v.go("/studio")
                page.wait_for_timeout(500)
                page.screenshot(path=str(out / f"list-{tag}.png"))
                v.go(f"/studio/{draft}")
                if not page.locator("#draft-export-button").count():
                    v.go(f"/studio/{draft}")  # a busy PC can drop one of the many reads
                page.locator("#draft-export-button").click()
                expect(page.locator("#export-notes")).to_be_visible()
                page.wait_for_timeout(400)
                page.screenshot(path=str(out / f"export-{tag}.png"))
                page.locator("app-draft-history summary").click()
                page.locator("app-draft-history [aria-expanded]").first.click()
                expect(page.locator("app-version-compare table")).to_be_visible()
                shot("app-draft-history", "versions")
                page.locator("#tab-ship").click()
                expect(page.locator(".along")).to_be_visible()
                shot("app-draft-ship", "ship")
                for name, which in (("waits", draft), ("ready", ready), ("answer", done)):
                    v.go(f"/studio/{which}?tab=test")
                    expect(page.locator("app-final-check .tape")).to_be_visible()
                    shot("app-final-check", f"final-{name}")
