"""An average that adapts to how the price moves."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, ClassVar

from pydantic import Field

from stonks.strategies.flow.base import Setting, SettingProblem
from stonks.strategies.flow.measure import LENGTH, Measure, WithPeriod
from stonks.strategies.flow.questions import RISING
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD


class Kama(Measure):
    kind = "measure.kama"
    question = RISING
    place = 40
    name = Words("Average price that adapts", "Μέση τιμή που προσαρμόζεται")
    trade_name = Words("Adaptive moving average (KAMA)", "Προσαρμοστικός κινητός μέσος όρος (KAMA)")
    sentence = Words(
        "An average price that speeds up in a trend and slows down when the price goes back "
        "and forth.",
        "Μια μέση τιμή που επιταχύνει σε μια τάση και επιβραδύνει όταν η τιμή πηγαινοέρχεται.",
    )
    subject = Words("The adapting average price", "Η προσαρμοζόμενη μέση τιμή")

    class Settings(WithPeriod):
        period: int = Field(default=10, ge=1, le=MAX_PERIOD)
        fast: int = Field(default=2, ge=1, le=MAX_PERIOD)
        slow: int = Field(default=30, ge=2, le=MAX_PERIOD)

    settings: ClassVar[Mapping[str, Setting]] = {
        "period": LENGTH,
        "fast": Setting(
            Words("Fastest length", "Ταχύτερη διάρκεια"),
            Words("Its length in a clear trend.", "Η διάρκειά της σε καθαρή τάση."),
            unit="candles",
            can_try=True,
        ),
        "slow": Setting(
            Words("Slowest length", "Βραδύτερη διάρκεια"),
            Words(
                "Its length when the price goes back and forth.",
                "Η διάρκειά της όταν η τιμή πηγαινοέρχεται.",
            ),
            unit="candles",
            can_try=True,
        ),
    }

    def problems(
        self, settings: Mapping[str, Any], inputs: Mapping[str, str]
    ) -> Iterator[SettingProblem]:
        fast, slow = settings.get("fast", 2), settings.get("slow", 30)
        if isinstance(fast, int) and isinstance(slow, int) and fast >= slow:
            yield SettingProblem(
                "fast",
                Words(
                    "The fastest length must be shorter than the slowest.",
                    "Η ταχύτερη διάρκεια πρέπει να είναι μικρότερη από τη βραδύτερη.",
                ),
                Words("Use 2 and 30, the usual pair.", "Βάλτε 2 και 30, το συνηθισμένο ζευγάρι."),
                {"fast": 2, "slow": 30},
            )
