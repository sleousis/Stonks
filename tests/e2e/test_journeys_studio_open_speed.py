"""A 40-block flow is ready to edit within 2 s on a desktop and 3 s on a
mid-range phone over 4G (REQ-FLOW-SPEED-6).

The clock starts when the draft's page is asked for and stops at the frame
after its first block can be opened: the block named "Buy when" is in the
page and enabled. The console's files are already cached from the sign-in,
as they are when a person opens a draft from the Studio list. The phone has
a CPU four times slower and the Fast 4G link (``tests/e2e/web_vitals.py``).

Shared runners are noisy, so the time is a warning in the test summary, as
timings are in ``tests/e2e/perf_check.py``. The journey fails only when the flow never
becomes ready to edit. The numbers in docs/capacity.md come from this file.
"""

from __future__ import annotations

import warnings
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Visit
from tests.e2e.flow_steps import step
from tests.e2e.web_vitals import FAST_4G, throttle

pytestmark = pytest.mark.e2e

BLOCKS = 40
BUDGET_MS = {"desktop": 2000.0, "phone": 3000.0}

#: Stamps ``window.__editable`` at the frame after the "Buy when" block is
#: in the page and can take a tap.
READY = """
(() => {
  const ready = () => [...document.querySelectorAll('.step-name, .block-name')].some(
    (e) => e.textContent.trim() === 'Buy when' && e.checkVisibility()
  );
  const watch = new MutationObserver(() => {
    if (!ready()) return;
    watch.disconnect();
    requestAnimationFrame(() => (window.__editable = performance.now()));
  });
  watch.observe(document, { childList: true, subtree: true });
})();
"""


def _forty_blocks(v: Visit, name: str) -> str:
    """A draft of the RSI template with measures added up to 40 blocks."""
    templates = v.api("GET", "/api/studio/templates").json()
    spec = next(t["spec"] for t in templates if t["id"].startswith("rsi"))
    made = v.api("POST", "/api/studio/drafts", data={"name": f"{name} base", "spec": spec})
    assert made.ok, made.text()
    document: dict[str, Any] = v.api("GET", f"/api/studio/drafts/{made.json()['id']}/flow").json()[
        "document"
    ]
    for i in range(BLOCKS - len(document["blocks"])):
        document["blocks"].append(
            {
                "id": f"m{i}",
                "kind": "measure.sma",
                "v": 1,
                "set": {"period": 5 + i},
                "in": {"prices": "names"},
            }
        )
    big = v.api("POST", "/api/studio/drafts", data={"name": name, "flow": document})
    assert big.ok, big.text()
    return big.json()["id"]


def test_a_forty_block_flow_is_ready_to_edit_in_time(browse, stack, viewport):
    v: Visit = browse(stack.trader)
    page = v.page
    draft_id = _forty_blocks(v, f"Forty {viewport}")
    page.add_init_script(READY)
    if v.phone:
        throttle(page, FAST_4G)
    v.go(f"/studio/{draft_id}")
    expect(step(page, "Buy when").first).to_be_visible(timeout=30_000)
    page.wait_for_function("window.__editable !== undefined", timeout=30_000)
    took = float(page.evaluate("window.__editable"))
    # Always said, so a CI log carries the number: over the budget it is a
    # finding, under it a record.
    verdict = "over" if took > BUDGET_MS[viewport] else "within"
    warnings.warn(
        f"REQ-FLOW-SPEED-6 {viewport}: a {BLOCKS}-block flow was ready to edit in "
        f"{took:.0f} ms, {verdict} its {BUDGET_MS[viewport]:.0f} ms",
        stacklevel=1,
    )
