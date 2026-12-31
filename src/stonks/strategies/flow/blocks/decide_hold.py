"""Which names to hold: buy, sell, ranking, places and stops."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar, Literal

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
from stonks.strategies.flow.market import add_signs
from stonks.strategies.flow.questions import HOW_MANY
from stonks.strategies.flow.types import FlowType
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD

_FROM_COST = Words("Counted from the price it paid.", "Μετρά από την τιμή που πλήρωσε.")
_NO_SELLS = Words(
    "Holds back new buys only. Sells always go through.",
    "Συγκρατεί μόνο τις νέες αγορές. Οι πωλήσεις γίνονται πάντα.",
)

#: The market filter's signs (REQ-STRAT-STUDIO-21). They are regime
#: conditions of :mod:`stonks.features.regime_conditions`, the seam the
#: regime wrappers use, and the VIX level reads through the macro condition
#: of ``MacroRegimeFilter``.
MARKET_TICKER = "SPY.US"
MARKET_AVERAGE = 200


def trend_sign(ticker: str, average: int) -> dict[str, Any]:
    """Risk off while ``ticker`` closes below its ``average``-day mean."""
    return {"kind": "price_trend", "ticker": ticker, "sma": average}


def vix_sign(level: float) -> dict[str, Any]:
    """Risk off while the VIX closes above ``level``."""
    return {
        "kind": "macro",
        "indicator": "vix_spot",
        "transform": "level",
        "threshold": float(level),
        "risk_off_when": "above",
        "publication_lag_days": 0,
        "max_staleness_days": 5,
    }


def sign_words(sign: Mapping[str, Any]) -> Words:
    """Why a sign held back new buys, as a clause with its own numbers."""
    if sign.get("kind") == "price_trend":
        return Words(
            "{t} was under its {n}-day average",
            "το {t} ήταν κάτω από τον μέσο όρο {n} ημερών του",
        ).fill(t=str(sign["ticker"]), n=int(sign["sma"]))
    level = f"{float(sign['threshold']):g}"
    return Words("the VIX was over {n}", "το VIX ήταν πάνω από {n}").fill(
        n=Words(level, level.replace(".", ","))
    )


def market_settings(gate: Any) -> dict[str, Any] | None:
    """The Hold settings that compile to ``gate``, or ``None`` when no
    settings say exactly that gate (another sign, another ``k``, a sign
    twice)."""
    if not isinstance(gate, dict) or gate.get("k", 1) != 1:
        return None
    signs = gate.get("conditions")
    if not isinstance(signs, list) or not signs:
        return None
    found: dict[str, Any] = {}
    for sign in signs:
        if not isinstance(sign, dict):
            return None
        ticker, average, level = sign.get("ticker"), sign.get("sma"), sign.get("threshold")
        if (
            "market_above_average" not in found
            and isinstance(ticker, str)
            and isinstance(average, int)
            and not isinstance(average, bool)
            and sign == trend_sign(ticker, average)
        ):
            found |= {
                "market_above_average": True,
                "market_ticker": ticker,
                "market_average": average,
            }
        elif (
            "calm_vix_at_most" not in found
            and isinstance(level, int | float)
            and not isinstance(level, bool)
            and sign == vix_sign(level)
        ):
            found["calm_vix_at_most"] = float(level)
        else:
            return None
    return found


class DecideHold(Block):
    kind = "decide.hold"
    lane: ClassVar[Lane] = "decide"
    question = HOW_MANY
    name = Words("Hold", "Κράτηση")
    trade_name = Words("Positions, ranking and stops", "Θέσεις, κατάταξη και stop")
    sentence = Words(
        "Buys the best stocks that say yes, up to a number of places, and sells on your rule or "
        "a stop.",
        "Αγοράζει τους καλύτερους τίτλους που λένε ναι, ως έναν αριθμό θέσεων, και πουλά με τον "
        "κανόνα σας ή με stop.",
    )
    subject = Words("This list of stocks to hold", "Αυτή η λίστα προς κατοχή")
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
            likely=("measure.roc", "measure.score", "measure.earnings_yield"),
        ),
        Input(
            "market",
            "market",
            Words("Buy only while", "Αγορά μόνο όσο"),
            Words("Buying only while", "Η αγορά μόνο όσο"),
            required=False,
        ),
        Input(
            "days",
            "days",
            Words("Decide on", "Απόφαση στις"),
            Words("Deciding on", "Η απόφαση στις"),
            required=False,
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
        market_above_average: bool = False
        market_ticker: str = Field(
            default=MARKET_TICKER, min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._^=-]+$"
        )
        market_average: int = Field(default=MARKET_AVERAGE, ge=2, le=MAX_PERIOD)
        calm_vix_at_most: float | None = Field(default=None, ge=5.0, le=100.0)

    settings: ClassVar[Mapping[str, Setting]] = {
        "prefer": Setting(
            Words("Prefer", "Προτίμηση"),
            Words(
                "Which stocks come first when there are more than free places.",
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
            Words("Sell after a fall of", "Πώληση μετά από πτώση"),
            _FROM_COST,
            unit="share",
            can_try=True,
        ),
        "take_profit": Setting(
            Words("Sell after a gain of", "Πώληση μετά από κέρδος"),
            _FROM_COST,
            unit="share",
            can_try=True,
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
            can_try=True,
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
            can_try=True,
        ),
        "trail_period": Setting(
            Words("Length for the stop that follows", "Διάρκεια για το stop που ακολουθεί"),
            unit="candles",
            can_try=True,
        ),
        "market_above_average": Setting(
            Words(
                "Buy only while the market is above its average",
                "Αγορά μόνο όσο η αγορά είναι πάνω από τον μέσο όρο της",
            ),
            _NO_SELLS,
        ),
        "market_ticker": Setting(
            Words("The market", "Η αγορά"),
            Words(
                "A ticker that stands for the market, such as SPY.US.",
                "Ένα σύμβολο που αντιπροσωπεύει την αγορά, όπως το SPY.US.",
            ),
        ),
        "market_average": Setting(
            Words("Its average over this many days", "Ο μέσος όρος της σε τόσες ημέρες"),
        ),
        "calm_vix_at_most": Setting(
            Words(
                "Buy only while the VIX fear index is at most",
                "Αγορά μόνο όσο ο δείκτης φόβου VIX είναι το πολύ",
            ),
            Words(
                "Holds back new buys while the market is frightened. It needs the VIX in the "
                "data, and without it buys go ahead.",
                "Συγκρατεί τις νέες αγορές όσο η αγορά φοβάται. Χρειάζεται το VIX στα δεδομένα, "
                "και χωρίς αυτό οι αγορές γίνονται κανονικά.",
            ),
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
        signs = []
        if s.market_above_average:
            signs.append(trend_sign(s.market_ticker, s.market_average))
        if s.calm_vix_at_most is not None:
            signs.append(vix_sign(s.calm_vix_at_most))
        add_signs(rules, signs)
        return rules.entry is not None and (sell is None or rules.exit is not None)
