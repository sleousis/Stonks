"""Which names to hold: buy, sell, ranking, places and stops."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar, Literal

from pydantic import Field

from stonks.strategies.flow.base import (
    Block,
    BlockSettings,
    Input,
    Lane,
    Node,
    RulesDraft,
    Setting,
)
from stonks.strategies.flow.questions import HOW_MANY
from stonks.strategies.flow.types import FlowType
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD

_FROM_COST = Words("Counted from the price it paid.", "Μετρά από την τιμή που πλήρωσε.")


class DecideHold(Block):
    kind = "decide.hold"
    lane: ClassVar[Lane] = "decide"
    question = HOW_MANY
    name = Words("Hold", "Κράτηση")
    trade_name = Words("Positions, ranking and stops", "Θέσεις, κατάταξη και stop")
    sentence = Words(
        "Buys the best names that say yes, up to a number of places, and sells on your rule or "
        "a stop.",
        "Αγοράζει τους καλύτερους τίτλους που λένε ναι, ως έναν αριθμό θέσεων, και πουλά με τον "
        "κανόνα σας ή με stop.",
    )
    subject = Words("This list of names to hold", "Αυτή η λίστα προς κατοχή")
    outputs: ClassVar[tuple[FlowType, ...]] = ("picks",)
    inputs: ClassVar[tuple[Input, ...]] = (
        Input("names", "names", Words("Choose from", "Επιλογή από"), Words("Hold", "Η κράτηση")),
        Input("buy", "yes_no", Words("Buy when", "Αγορά όταν"), Words("Buy", "Η αγορά")),
        Input(
            "sell",
            "yes_no",
            Words("Sell when", "Πώληση όταν"),
            Words("Sell", "Η πώληση"),
            required=False,
        ),
        Input(
            "rank",
            "number",
            Words("Best by", "Καλύτεροι κατά"),
            Words("The ranking", "Η κατάταξη"),
        ),
    )

    class Settings(BlockSettings):
        prefer: Literal["high", "low"] = "high"
        most: int = Field(default=5, ge=1, le=100)
        new_at_once: int | None = Field(default=None, ge=1, le=100)
        sell_when_buy_stops: bool = False
        stop_loss: float | None = Field(default=None, gt=0.0, lt=1.0)
        take_profit: float | None = Field(default=None, gt=0.0, le=100.0)
        trail_by_volatility: float | None = Field(default=None, ge=0.25, le=3.0)
        trail_by_moves: float | None = Field(default=None, ge=1.0, le=6.0)
        trail_period: int = Field(default=20, ge=2, le=MAX_PERIOD)

    settings: ClassVar[Mapping[str, Setting]] = {
        "prefer": Setting(
            Words("Prefer", "Προτίμηση"),
            Words(
                "Which names come first when there are more than free places.",
                "Ποιοι τίτλοι προηγούνται όταν είναι περισσότεροι από τις ελεύθερες θέσεις.",
            ),
            choices={
                "high": Words("The highest first", "Πρώτα οι υψηλότεροι"),
                "low": Words("The lowest first", "Πρώτα οι χαμηλότεροι"),
            },
        ),
        "most": Setting(Words("Hold at most", "Κράτηση το πολύ"), unit="names"),
        "new_at_once": Setting(
            Words("New buys at a time", "Νέες αγορές κάθε φορά"),
            Words(
                "Leave it empty to fill every free place.",
                "Αφήστε το κενό για να γεμίζει κάθε ελεύθερη θέση.",
            ),
            unit="names",
        ),
        "sell_when_buy_stops": Setting(
            Words(
                "Sell when the buy rule stops being true",
                "Πώληση όταν πάψει να ισχύει ο κανόνας αγοράς",
            )
        ),
        "stop_loss": Setting(
            Words("Sell after a fall of", "Πώληση μετά από πτώση"), _FROM_COST, unit="share"
        ),
        "take_profit": Setting(
            Words("Sell after a gain of", "Πώληση μετά από κέρδος"), _FROM_COST, unit="share"
        ),
        "trail_by_volatility": Setting(
            Words(
                "Stop that follows the price, by volatility",
                "Stop που ακολουθεί την τιμή, κατά μεταβλητότητα",
            ),
            Words(
                "Sells when the price falls this many times its yearly volatility below its best "
                "close. 0.5 is common.",
                "Πουλά όταν η τιμή πέσει τόσες φορές την ετήσια μεταβλητότητά της κάτω από το "
                "καλύτερο κλείσιμο. Το 0.5 είναι συνηθισμένο.",
            ),
            unit="times",
        ),
        "trail_by_moves": Setting(
            Words(
                "Stop that follows the price, by usual moves",
                "Stop που ακολουθεί την τιμή, κατά συνηθισμένες κινήσεις",
            ),
            Words(
                "Sells when the price falls this many usual moves (ATR) below its best close.",
                "Πουλά όταν η τιμή πέσει τόσες συνηθισμένες κινήσεις (ATR) κάτω από το καλύτερο "
                "κλείσιμο.",
            ),
            unit="times",
        ),
        "trail_period": Setting(
            Words("Length for the stop that follows", "Διάρκεια για το stop που ακολουθεί"),
            unit="candles",
        ),
    }

    def into_rules(self, node: Node, rules: RulesDraft) -> bool:
        s, inputs = node.settings, node.inputs
        buy, sell = inputs["buy"], inputs.get("sell")
        rules.entry = buy.block.condition(buy)
        rules.exit = sell.block.condition(sell) if sell is not None else None
        rules.exit_when_entry_false = s.sell_when_buy_stops
        rules.rank = {"by": inputs["rank"].id, "order": "asc" if s.prefer == "low" else "desc"}
        rules.sizing |= {"max_positions": s.most, "top_k": s.new_at_once}
        rules.risk = {
            "stop_loss_pct": s.stop_loss,
            "take_profit_pct": s.take_profit,
            "trailing_stop_vol_multiple": s.trail_by_volatility,
            "trailing_stop_atr_multiple": s.trail_by_moves,
            "trailing_stop_period": s.trail_period,
        }
        return rules.entry is not None and (sell is None or rules.exit is not None)
