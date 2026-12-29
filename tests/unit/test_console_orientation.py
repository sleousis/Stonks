"""The console never locks the screen's orientation (REQ-UX-PHONE-12, WCAG 1.3.4).

The installed app's manifest sets no fixed orientation, no code asks the
browser to lock it, and no style hides content in one orientation. The
browser half (a page and an open sheet survive a turn) is
``tests/e2e/test_reflow.py``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"
SOURCES = [
    p
    for p in (WEB / "src").rglob("*")
    if p.suffix in {".ts", ".scss", ".css", ".html"} and not p.name.endswith(".spec.ts")
]

#: An ``@media`` block on orientation, up to its first closing brace pair.
_ORIENTATION_MEDIA = re.compile(r"@media[^{]*orientation[^{]*\{(?P<body>[^@]*?\}\s*)\}", re.S)


def test_the_manifest_fixes_no_orientation():
    manifest = json.loads((WEB / "public" / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest.get("orientation", "any") == "any", manifest.get("orientation")


def test_no_code_locks_the_orientation():
    found = [
        str(p.relative_to(WEB))
        for p in SOURCES
        if re.search(r"orientation\s*\.\s*lock\s*\(", p.read_text(encoding="utf-8"))
    ]
    assert not found, f"orientation locked in {found}"


def test_no_style_hides_content_in_one_orientation():
    found = []
    for p in SOURCES:
        for m in _ORIENTATION_MEDIA.finditer(p.read_text(encoding="utf-8")):
            if re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", m.group("body")):
                found.append(str(p.relative_to(WEB)))
    assert not found, f"content hidden by orientation in {found}"


def test_the_checks_see_a_lock():
    """The patterns above catch what they are for."""
    style = "@media (orientation: portrait) {\n  .rail { display: none; }\n}"
    assert _ORIENTATION_MEDIA.search(style)
    body = _ORIENTATION_MEDIA.search(style).group("body")  # type: ignore[union-attr]
    assert re.search(r"display\s*:\s*none", body)
    assert re.search(r"orientation\s*\.\s*lock\s*\(", "screen.orientation.lock('portrait')")
