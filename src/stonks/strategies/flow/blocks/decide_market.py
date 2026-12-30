"""Buy only while the whole market looks calm (REQ-FLOW-BLOCK-4)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, ClassVar

from pydantic import Field

from stonks.strategies.flow.base import (
    BlockSettings,
    DataTable,
    Input,
    Node,
    RulesDraft,
    Setting,
    SettingProblem,
)
from stonks.strategies.flow.blocks.decide_hold import (
    MARKET_AVERAGE,
    MARKET_TICKER,
    trend_sign,
    vix_sign,
)
from stonks.strategies.flow.market import MarketGate, add_signs
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD


class DecideMarket(MarketGate):
    kind = "decide.market"
    place = 10
    name = Words("Market is calm", "Η αγορά είναι ήρεμη")
    trade_name = Words("Regime gate", "Φίλτρο καθεστώτος αγοράς")
    sentence = Words(
        "One yes or no for the whole market. It only holds back new buys. Sells always go through.",
        "Ένα ναι ή όχι για όλη την αγορά. Συγκρατεί μόνο τις νέες αγορές. Οι πωλήσεις γίνονται "
        "πάντα.",
    )
    subject = Words("The market check", "Ο έλεγχος της αγοράς")
    inputs: ClassVar[tuple[Input, ...]] = (
        Input(
            "also",
            "market",
            Words("And also", "Και επίσης"),
            Words("The market check", "Ο έλεγχος της αγοράς"),
            required=False,
        ),
    )
    reads: ClassVar[tuple[DataTable, ...]] = ("bars", "splits", "dividends", "macro")

    class Settings(BlockSettings):
        above_average: bool = True
        ticker: str = Field(
            default=MARKET_TICKER, min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._^=-]+$"
        )
        average: int = Field(default=MARKET_AVERAGE, ge=2, le=MAX_PERIOD)
        vix_at_most: float | None = Field(default=None, ge=5.0, le=100.0)

    settings: ClassVar[Mapping[str, Setting]] = {
        "above_average": Setting(
            Words("The market is above its average", "Η αγορά είναι πάνω από τον μέσο όρο της")
        ),
        "ticker": Setting(
            Words("The market", "Η αγορά"),
            Words(
                "A ticker that stands for the market, such as SPY.US.",
                "Ένα σύμβολο που αντιπροσωπεύει την αγορά, όπως το SPY.US.",
            ),
        ),
        "average": Setting(
            Words("Its average over this many days", "Ο μέσος όρος της σε τόσες ημέρες")
        ),
        "vix_at_most": Setting(
            Words("The VIX fear index is at most", "Ο δείκτης φόβου VIX είναι το πολύ"),
            Words(
                "It needs the VIX in the data. Without it buys go ahead.",
                "Χρειάζεται το VIX στα δεδομένα. Χωρίς αυτό οι αγορές γίνονται κανονικά.",
            ),
        ),
    }

    def problems(
        self, settings: Mapping[str, Any], inputs: Mapping[str, str]
    ) -> Iterator[SettingProblem]:
        if settings.get("above_average", True) is False and settings.get("vix_at_most") is None:
            yield SettingProblem(
                "above_average",
                Words("This check asks nothing.", "Αυτός ο έλεγχος δεν ρωτά τίποτα."),
                Words(
                    "Compare the market with its average.",
                    "Συγκρίνετε την αγορά με τον μέσο όρο της.",
                ),
                {"above_average": True},
            )

    def into_rules(self, node: Node, rules: RulesDraft) -> bool:
        s = node.settings
        signs = [trend_sign(s.ticker, s.average)] if s.above_average else []
        if s.vix_at_most is not None:
            signs.append(vix_sign(s.vix_at_most))
        add_signs(rules, signs)
        return bool(signs)
