"""The Going live page shows these server sentences, so each one has Greek."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stonks.app.options_live import LEVEL_TEXT
from stonks.options.live.gate import US_ONLY, options_live_state, region_note

CATALOGUE = Path(__file__).parents[2] / "web/src/app/core/i18n/el.json"
#: The one sentence with a stage id. The card rewrites it in its own words.
STAGE = "the portfolio is at stage broker_paper, not live_small or higher"


def _sentences() -> list[str]:
    closed = options_live_state(False, "broker_paper", "none", quotes=False).reasons
    assert STAGE in closed
    notes = [note for note in (region_note("eu"), region_note("uk")) if note]
    assert len(notes) == 2
    return [*LEVEL_TEXT.values(), US_ONLY, *notes, *(r for r in closed if r != STAGE)]


@pytest.mark.parametrize("sentence", _sentences())
def test_every_live_options_sentence_has_greek(sentence: str) -> None:
    assert sentence in json.loads(CATALOGUE.read_text(encoding="utf-8"))
