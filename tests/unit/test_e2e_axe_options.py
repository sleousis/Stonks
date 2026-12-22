"""The browser suite's axe run names the WCAG 2.2 AA rules (REQ-UX-A11Y-2, REQ-QUAL-A11Y-2)."""

from __future__ import annotations

from tests.e2e.a11y import AXE_OPTIONS, MOUSE_PX, TOUCH_PX


def test_axe_runs_the_wcag_22_aa_tags_and_target_size():
    assert AXE_OPTIONS["runOnly"]["type"] == "tag"
    assert {"wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"} <= set(
        AXE_OPTIONS["runOnly"]["values"]
    )
    assert AXE_OPTIONS["rules"]["target-size"] == {"enabled": True}


def test_the_target_sizes_are_the_ones_the_design_names():
    assert (TOUCH_PX, MOUSE_PX) == (44, 24)
