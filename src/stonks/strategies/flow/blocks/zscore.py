"""Distance from the usual level in standard deviations."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from pydantic import Field

from stonks.strategies.flow.base import Setting
from stonks.strategies.flow.measure import LENGTH, SOURCE, Measure, WithSource
from stonks.strategies.flow.questions import FALLEN
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD


class ZScore(Measure):
    kind = "measure.zscore"
    question = FALLEN
    place = 20
    name = Words(
        "Distance from its usual price",
        "Απόσταση από τη συνηθισμένη τιμή",
    )
    trade_name = Words(
        "Z-score",
        "Z-score",
    )
    sentence = Words(
        "How far the price is from its usual level. Minus 2 is unusually low, 2 unusually high.",
        "Πόσο απέχει η τιμή από το συνηθισμένο της επίπεδο. Το μείον 2 είναι ασυνήθιστα χαμηλά, το 2 ασυνήθιστα ψηλά.",
    )
    subject = Words(
        "The distance from the usual price",
        "Η απόσταση από τη συνηθισμένη τιμή",
    )
    usual_limit = ("<", -2.0)

    class Settings(WithSource):
        period: int = Field(default=20, ge=2, le=MAX_PERIOD)

    settings: ClassVar[Mapping[str, Setting]] = {"period": LENGTH, "source": SOURCE}
