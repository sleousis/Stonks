"""The shortcut list in docs/ui.md names pages as the console does (REQ-UX-NAV-11).

The console registers a ``g`` then a key for every menu item and sub page
that has a ``key`` (``shell/nav-items.ts``, ``shell/shell-commands.ts``).
The docs list each pair as `` `g k` Name ``. A renamed page or a moved key
must change both, so retired names (Health, Users, Leaderboard) cannot linger.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHELL = ROOT / "web" / "src" / "app" / "shell"
UI_DOC = ROOT / "docs" / "ui.md"

# A flat object literal: the nav items and sub pages have no nested braces.
_OBJECT = re.compile(r"\{[^{}]*\}", re.S)
_LABEL = re.compile(r"label:\s*msg\((['\"])(.+?)\1\)")
_KEY = re.compile(r"\bkey:\s*'(.)'")
_DOC_PAIR = re.compile(r"`g (.)`\s+([^,`()]+?)(?=,|\)|\s+and for\b|$)")


def _code_shortcuts() -> dict[str, str]:
    pairs: dict[str, str] = {}
    for name in ("nav-items.ts", "shell-commands.ts"):
        text = (SHELL / name).read_text(encoding="utf-8")
        for obj in _OBJECT.findall(text):
            label, key = _LABEL.search(obj), _KEY.search(obj)
            # `n b` and `n t` are actions, not page jumps.
            if label and key and "prefix: 'n'" not in obj:
                assert key.group(1) not in pairs, f"g {key.group(1)} is registered twice"
                pairs[key.group(1)] = label.group(2)
    return pairs


def _doc_paragraph() -> str:
    text = UI_DOC.read_text(encoding="utf-8")
    start = text.index("`g` then a key jumps between")
    end = text.index("`n b`", start)
    return " ".join(text[start:end].split())


def _doc_shortcuts() -> dict[str, str]:
    pairs: dict[str, str] = {}
    for key, name in _DOC_PAIR.findall(_doc_paragraph()):
        name = re.sub(r"^and for admins\s+", "", name.strip())
        assert key not in pairs, f"docs/ui.md lists g {key} twice"
        pairs[key] = name
    return pairs


def test_code_registers_page_shortcuts() -> None:
    code = _code_shortcuts()
    assert code["m"] == "Today"
    assert len(code) >= 20


def test_docs_list_every_shortcut_under_its_current_name() -> None:
    assert _doc_shortcuts() == _code_shortcuts()


def test_docs_use_no_retired_page_names() -> None:
    paragraph = _doc_paragraph()
    for retired in ("Health", "Users", "Trial results", "Leaderboard", "Strategy review"):
        assert f" {retired}" not in paragraph, retired
