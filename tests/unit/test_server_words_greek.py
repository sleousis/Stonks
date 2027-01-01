"""Words the server sends and the console shows have Greek (REQ-QUAL-I18N-12).

The console's own check reads only the console's code. These names and
sentences live in Python, so a new one fails here until ``el.json`` has it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from stonks.app.library import builtin_ideas
from stonks.app.market_breadth import STOCK_RULE_LABEL
from stonks.breadth.compute import AboveAverage, Breadth, describe
from stonks.calendars.importance import IMPORTANCE_LABELS
from stonks.insights.agreement import judge
from stonks.lab.catalog import strategy_catalog
from stonks.notify.prefs import EVENT_ALERT_TOPICS
from stonks.screener.registry import all_metrics

I18N = Path(__file__).resolve().parents[2] / "web/src/app/core/i18n"
GREEK: dict[str, str] = json.loads((I18N / "el.json").read_text(encoding="utf-8"))
SENTENCES = [
    a or b
    for a, b in re.findall(
        r"msg\(\s*(?:'([^']+)'|\"([^\"]+)\")", (I18N / "server-text.ts").read_text(encoding="utf-8")
    )
]


def _known(text: str) -> bool:
    """The console can say ``text`` in Greek, whole or by its pattern."""
    if text in GREEK:
        return True
    for sentence in SENTENCES:
        parts = [re.escape(p) for p in re.split(r"\{\w+\}", sentence)]
        if len(parts) > 1 and re.fullmatch("(.+?)".join(parts), text):
            return sentence in GREEK
    return False


def _ours(cls: type) -> bool:
    return cls.__module__.startswith("stonks.")


def test_names_shown_from_the_server_have_greek():
    names = {
        *EVENT_ALERT_TOPICS.values(),
        *IMPORTANCE_LABELS.values(),
        *(m.label for m in all_metrics()),
        *(m.description for m in all_metrics()),
        *(getattr(c, "summary", "") for c in strategy_catalog().values() if _ours(c)),
        *(idea.title for idea in builtin_ideas()),
        STOCK_RULE_LABEL,
    } - {""}
    assert sorted(n for n in names if n not in GREEK) == []


def _breadth(up: int, down: int, pct: float, dist: int, high: int) -> Breadth:
    over = AboveAverage(days=200, count=1, eligible=2, pct=pct)
    return Breadth(
        as_of=None,
        members=up + down,
        advancers=up,
        decliners=down,
        unchanged=0,
        advance_decline_ratio=None,
        above_50=over,
        above_200=over,
        new_highs=high,
        new_lows=1,
        high_low_window=252,
        index="SPY.US",
        distribution_days=dist,
        distribution_dates=[],
        distribution_window=25,
        lines=[],
    )


@pytest.mark.parametrize(
    ("up", "down", "pct", "dist", "high"),
    [(9, 1, 0.7, 6, 1), (1, 9, 0.2, 3, 4), (5, 5, 0.5, 1, 0)],
)
def test_every_breadth_sentence_has_greek(up, down, pct, dist, high):
    lines = describe(_breadth(up, down, pct, dist, high))
    assert len(lines) == 4
    assert [line.text for line in lines if not _known(line.text)] == []


@pytest.mark.parametrize("is_return", [True, False])
@pytest.mark.parametrize("expected", [None, 0.0, 0.02, -0.02])
def test_every_opinion_has_greek(expected, is_return):
    assert _known(judge("long", expected, is_return=is_return)[1])
