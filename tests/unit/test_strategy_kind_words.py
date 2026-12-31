"""Every strategy class the lab offers has its plain title in the console's
word list, so its kind reads the same on every page and in Greek
(REQ-QUAL-I18N-11)."""

from __future__ import annotations

import re
from pathlib import Path

from stonks.lab.catalog import strategy_catalog
from stonks.strategies.words import plain_title

WORDS = Path(__file__).resolve().parents[2] / "web/src/app/shared/strategy-kinds.ts"


def console_kinds() -> dict[str, str]:
    text = WORDS.read_text(encoding="utf-8")
    return {
        m[1]: m[2] or m[3]
        for m in re.finditer(r"^  (\w+): msg\((?:'([^']*)'|\"([^\"]*)\")\)", text, re.M)
    }


def test_every_built_in_strategy_has_its_title_in_the_console() -> None:
    known = console_kinds()
    wrong = {
        cls.__name__: plain_title(cls)
        for cls in strategy_catalog().values()
        if cls.__module__.startswith("stonks.") and known.get(cls.__name__) != plain_title(cls)
    }
    assert wrong == {}, "add each to web/src/app/shared/strategy-kinds.ts, with Greek in el.json"
