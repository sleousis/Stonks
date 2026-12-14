"""Every report page ends with the not-advice line of the console's copy deck
(REQ-QUAL-COMP-1, REQ-QUAL-COMP-2)."""

from __future__ import annotations

import ast
from pathlib import Path

from stonks.reporting.html import DISCLAIMER, disclaimer_footer

ROOT = Path(__file__).resolve().parents[2]
REPORTING = ROOT / "src" / "stonks" / "reporting"
DECK = ROOT / "web" / "src" / "app" / "shared" / "ui" / "disclaimer-copy.ts"


def test_the_reports_and_the_console_say_the_same_words():
    assert f"'{DISCLAIMER}'" in DECK.read_text(encoding="utf-8")


def test_the_line_says_advice_past_loss_and_simulated():
    html = disclaimer_footer()
    assert "Not financial advice" in html
    assert "do not predict future ones" in html
    assert "you can lose money" in html
    assert "results are simulated" in html


def test_every_report_page_carries_the_line():
    """Any module here that writes a whole page also calls the footer, so a
    new report cannot leave it out."""
    pages = []
    for path in sorted(REPORTING.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "<!doctype html>" not in source.lower():
            continue
        pages.append(path.stem)
        calls = {
            node.func.id
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        assert "disclaimer_footer" in calls, path.name
    assert {"factors", "importance", "render", "signals", "tearsheet"} <= set(pages)
