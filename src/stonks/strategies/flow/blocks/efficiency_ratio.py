"""Kaufman efficiency ratio."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from pydantic import Field

from stonks.strategies.flow.base import Setting
from stonks.strategies.flow.measure import LENGTH, Measure, WithPeriod
from stonks.strategies.flow.questions import MOVES
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD


class EfficiencyRatio(Measure):
    kind = "measure.efficiency_ratio"
    question = MOVES
    place = 20
    name = Words(
        "Straightness of the move",
        "Ευθύτητα της κίνησης",
    )
    trade_name = Words(
        "Efficiency ratio",
        "Λόγος αποδοτικότητας",
    )
    sentence = Words(
        "From 0, when the price only goes back and forth, to 1, when it moves in a straight line.",
        "Από 0, όταν η τιμή μόνο πηγαινοέρχεται, έως 1, όταν κινείται σε ευθεία γραμμή.",
    )
    subject = Words(
        "The straightness of the move",
        "Η ευθύτητα της κίνησης",
    )
    usual_limit = (">", 0.3)

    class Settings(WithPeriod):
        period: int = Field(default=10, ge=1, le=MAX_PERIOD)

    settings: ClassVar[Mapping[str, Setting]] = {"period": LENGTH}
