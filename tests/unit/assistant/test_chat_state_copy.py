"""The server's English words that the console shows in the reader's
language: each must be marked in the console and have its Greek text
(CHAT-STATE-2, CHAT-STATE-6, REQ-QUAL-I18N-9)."""

from __future__ import annotations

import json
from pathlib import Path

from stonks.app.assistant_starters import GENERIC
from stonks.assistant.widgets import empty

ROOT = Path(__file__).resolve().parents[3]
EL = ROOT / "web" / "src" / "app" / "core" / "i18n" / "el.json"
EMPTY_RESULT = ROOT / "web" / "src" / "app" / "pages" / "assistant" / "chat" / "widgets"
EMPTY_RESULT = EMPTY_RESULT / "empty-result.ts"


def _greek() -> dict[str, str]:
    return json.loads(EL.read_text(encoding="utf-8"))


def test_every_empty_next_step_is_marked_in_the_console_and_has_greek() -> None:
    source = EMPTY_RESULT.read_text(encoding="utf-8")
    greek = _greek()
    steps = {step for _thing, step, _link in empty._NEXT.values()}
    steps |= {"Try a wider range or another name.", "Nothing here yet."}
    for step in steps:
        assert f"msg('{step}')" in source, step
        assert greek.get(step), step


def test_every_first_use_starter_has_greek() -> None:
    greek = _greek()
    for _sid, text, _kind in GENERIC:
        assert greek.get(text), text
