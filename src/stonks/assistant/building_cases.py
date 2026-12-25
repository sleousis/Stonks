"""Twenty described strategies, each in English and in Greek, and the rules
each one means (REQ-FLOW-AI-3, REQ-LEAD-AI-1).

A case is what a person would type. ``rules`` is the one right answer: the
sentence states every number that matters, so two people would write the same
rules from it. Where a sentence leaves something open, ``open_parts`` names it
and any choice is right. Rules are typed in a short form, ``"close >
sma:200"``: a measure with its period, and ``volume`` as a third part when an
average reads volume.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class BuildingCase:
    name: str
    en: str
    el: str
    rules: dict[str, Any]
    #: Parts the sentence leaves open (see ``PARTS`` in ``eval_building``).
    open_parts: tuple[str, ...] = ()

    def prompt(self, language: str) -> str:
        """What the person types: a request to build, then the idea."""
        if language == "el":
            return f"Φτιάξε μου ένα πρόχειρο στρατηγικής. {self.el}"
        return f"Make me a strategy draft. {self.en}"


def rules(
    buy: str,
    sell: str = "",
    *,
    first: str,
    most: int,
    interval: str = "1d",
    tickers: list[str] | None = None,
    classes: tuple[str, ...] = ("equity",),
    a_day: int | None = None,
    share: float = 1.0,
    **stops: float,
) -> dict[str, Any]:
    """The rule spec of a short form. ``first`` is ``"high roc:60"``."""
    measures: dict[str, dict[str, Any]] = {}

    def operand(text: str) -> dict[str, Any]:
        try:
            return {"type": "constant", "value": float(text)}
        except ValueError:
            pass
        kind, *rest = text.split(":")
        body: dict[str, Any] = {"kind": kind}
        if rest:
            body["period"] = int(rest[0])
        if len(rest) > 1:
            body["source"] = rest[1]
        name = "_".join([kind, *rest])
        measures[name] = {"id": name, **body}
        return {"type": "indicator", "id": name}

    def condition(text: str) -> dict[str, Any]:
        for word, kind in ((" or ", "any"), (" and ", "all")):
            if word in text:
                parts = [condition(p) for p in text.split(word)]
                return {"type": kind, "conditions": parts}
        left, op, right = text.split()
        return {"type": "compare", "left": operand(left), "op": op, "right": operand(right)}

    order, ranked = first.split()
    spec = {
        "version": 1,
        "interval": interval,
        "universe": {"asset_classes": list(classes), "tickers": tickers},
        "entry": condition(buy),
        "exit": condition(sell) if sell else None,
        "rank": {"by": operand(ranked)["id"], "order": "desc" if order == "high" else "asc"},
        "sizing": {"max_positions": most, "top_k": a_day, "allocation": share},
        "risk": stops,
    }
    return {**spec, "indicators": list(measures.values())}


BUILDING_CASES: tuple[BuildingCase, ...] = (
    BuildingCase(
        "average_cross",
        "Buy a stock when its 50 day average price crosses above its 200 day average, and sell"
        " it when the 50 day average crosses back below. Hold at most 10 stocks and prefer the"
        " ones that rose most over 120 days.",
        "Αγόρασε μια μετοχή όταν ο μέσος όρος 50 ημερών της τιμής της περάσει πάνω από τον μέσο"
        " όρο 200 ημερών, και πούλησέ την όταν ο μέσος όρος 50 ημερών περάσει ξανά από κάτω."
        " Κράτα το πολύ 10 μετοχές και προτίμησε όσες ανέβηκαν περισσότερο σε 120 ημέρες.",
        rules(
            "sma:50 crosses_above sma:200",
            "sma:50 crosses_below sma:200",
            first="high roc:120",
            most=10,
        ),
    ),
    BuildingCase(
        "dip_in_a_rise",
        "Buy stocks whose 14 day RSI is under 30 while the price is above its 200 day average."
        " Sell when the RSI goes over 55. At most 5 stocks, the lowest RSI first.",
        "Αγόρασε μετοχές με RSI 14 ημερών κάτω από 30, όσο η τιμή είναι πάνω από τον μέσο όρο"
        " 200 ημερών. Πούλησε όταν το RSI ξεπεράσει το 55. Το πολύ 5 μετοχές, πρώτα όσες έχουν"
        " το χαμηλότερο RSI.",
        rules("rsi:14 < 30 and close > sma:200", "rsi:14 > 55", first="low rsi:14", most=5),
    ),
    BuildingCase(
        "new_high",
        "Buy when the price closes above the highest high of the last 20 days. Sell when it"
        " closes below the lowest low of the last 10 days. At most 8 stocks, the biggest 60 day"
        " gain first.",
        "Αγόρασε όταν η τιμή κλείσει πάνω από το υψηλότερο υψηλό των τελευταίων 20 ημερών."
        " Πούλησε όταν κλείσει κάτω από το χαμηλότερο χαμηλό των τελευταίων 10 ημερών. Το πολύ 8"
        " μετοχές, πρώτα όσες έχουν τη μεγαλύτερη άνοδο 60 ημερών.",
        rules(
            "close > donchian_high:20",
            "close < donchian_low:10",
            first="high roc:60",
            most=8,
        ),
    ),
    BuildingCase(
        "strongest_ten",
        "Hold the 10 stocks that rose most over the last 120 days, but only ones that rose at"
        " all. Sell a stock as soon as its 120 day return is negative.",
        "Κράτα τις 10 μετοχές που ανέβηκαν περισσότερο τις τελευταίες 120 ημέρες, αλλά μόνο αν"
        " ανέβηκαν. Πούλησε μια μετοχή μόλις η απόδοσή της 120 ημερών γίνει αρνητική.",
        rules("roc:120 > 0", "roc:120 < 0", first="high roc:120", most=10),
    ),
    BuildingCase(
        "with_a_stop",
        "Buy when the price is above its 100 day average and sell when it is below it. Also"
        " sell any stock that lost 8% since it was bought. 5 stocks at most, the biggest 100 day"
        " gain first.",
        "Αγόρασε όταν η τιμή είναι πάνω από τον μέσο όρο 100 ημερών και πούλησε όταν είναι κάτω"
        " από αυτόν. Πούλησε επίσης κάθε μετοχή που έχασε 8% από την αγορά της. Το πολύ 5"
        " μετοχές, πρώτα όσες έχουν τη μεγαλύτερη άνοδο 100 ημερών.",
        rules(
            "close > sma:100",
            "close < sma:100",
            first="high roc:100",
            most=5,
            stop_loss_pct=0.08,
        ),
    ),
    BuildingCase(
        "quick_bounce",
        "Buy when the 2 day RSI is under 10. Sell only when the stock gained 5% or lost 3%"
        " since it was bought. At most 4 stocks, the lowest RSI first.",
        "Αγόρασε όταν το RSI 2 ημερών είναι κάτω από 10. Πούλησε μόνο όταν η μετοχή κερδίσει 5%"
        " ή χάσει 3% από την αγορά της. Το πολύ 4 μετοχές, πρώτα όσες έχουν το χαμηλότερο RSI.",
        rules("rsi:2 < 10", first="low rsi:2", most=4, stop_loss_pct=0.03, take_profit_pct=0.05),
    ),
    BuildingCase(
        "exponential_averages",
        "Hold a stock while its 12 day exponential average is above its 26 day exponential"
        " average, and sell when it is below. At most 6 stocks, the biggest 30 day gain first.",
        "Κράτα μια μετοχή όσο ο εκθετικός μέσος όρος 12 ημερών είναι πάνω από τον εκθετικό μέσο"
        " όρο 26 ημερών, και πούλησε όταν είναι κάτω. Το πολύ 6 μετοχές, πρώτα όσες έχουν τη"
        " μεγαλύτερη άνοδο 30 ημερών.",
        rules("ema:12 > ema:26", "ema:12 < ema:26", first="high roc:30", most=6),
    ),
    BuildingCase(
        "busy_days",
        "Buy when the price is above its 50 day average and the day's volume is above the 20 day"
        " average volume. Sell when the price is below its 50 day average. At most 6 stocks, the"
        " biggest 20 day gain first.",
        "Αγόρασε όταν η τιμή είναι πάνω από τον μέσο όρο 50 ημερών και ο όγκος της ημέρας είναι"
        " πάνω από τον μέσο όγκο 20 ημερών. Πούλησε όταν η τιμή είναι κάτω από τον μέσο όρο 50"
        " ημερών. Το πολύ 6 μετοχές, πρώτα όσες έχουν τη μεγαλύτερη άνοδο 20 ημερών.",
        rules(
            "close > sma:50 and volume > sma:20:volume",
            "close < sma:50",
            first="high roc:20",
            most=6,
        ),
    ),
    BuildingCase(
        "cheap_and_profitable",
        "Buy companies with an earnings yield over 8% and a return on equity over 15%. Sell when"
        " the earnings yield falls under 4%. Hold at most 20, the highest earnings yield first.",
        "Αγόρασε εταιρείες με απόδοση κερδών πάνω από 8% και απόδοση ιδίων κεφαλαίων πάνω από"
        " 15%. Πούλησε όταν η απόδοση κερδών πέσει κάτω από 4%. Κράτα το πολύ 20, πρώτα όσες"
        " έχουν την υψηλότερη απόδοση κερδών.",
        rules(
            "earnings_yield > 0.08 and roe > 0.15",
            "earnings_yield < 0.04",
            first="high earnings_yield",
            most=20,
        ),
    ),
    BuildingCase(
        "little_debt",
        "Buy companies whose gross margin is over 40% and whose debts are under 30% of their"
        " assets. Sell when the gross margin falls under 30%. At most 15 companies, the highest"
        " gross margin first.",
        "Αγόρασε εταιρείες με μικτό περιθώριο κέρδους πάνω από 40% και χρέη κάτω από το 30% των"
        " στοιχείων ενεργητικού τους. Πούλησε όταν το μικτό περιθώριο πέσει κάτω από 30%. Το πολύ"
        " 15 εταιρείες, πρώτα όσες έχουν το υψηλότερο μικτό περιθώριο.",
        rules(
            "gross_margin > 0.4 and leverage < 0.3",
            "gross_margin < 0.3",
            first="high gross_margin",
            most=15,
        ),
    ),
    BuildingCase(
        "two_ways_out",
        "Buy when the price is above its 50 day average and the 14 day RSI is under 60. Sell"
        " when the RSI is over 70 or the price is below its 50 day average. At most 5 stocks,"
        " the lowest RSI first.",
        "Αγόρασε όταν η τιμή είναι πάνω από τον μέσο όρο 50 ημερών και το RSI 14 ημερών είναι"
        " κάτω από 60. Πούλησε όταν το RSI είναι πάνω από 70 ή η τιμή είναι κάτω από τον μέσο όρο"
        " 50 ημερών. Το πολύ 5 μετοχές, πρώτα όσες έχουν το χαμηλότερο RSI.",
        rules(
            "close > sma:50 and rsi:14 < 60",
            "rsi:14 > 70 or close < sma:50",
            first="low rsi:14",
            most=5,
        ),
    ),
    BuildingCase(
        "two_named_funds",
        "Trade only SPY.US and QQQ.US, with half the money in each. Hold each one while its price"
        " is above its 200 day average and sell it when it is below.",
        "Κάνε συναλλαγές μόνο με SPY.US και QQQ.US, με τα μισά χρήματα στο καθένα. Κράτα το"
        " καθένα όσο η τιμή του είναι πάνω από τον μέσο όρο 200 ημερών και πούλησέ το όταν είναι"
        " κάτω.",
        rules(
            "close > sma:200",
            "close < sma:200",
            first="high close",
            most=2,
            tickers=["SPY.US", "QQQ.US"],
        ),
        open_parts=("which comes first",),
    ),
    BuildingCase(
        "crypto_trend",
        "For crypto only: hold a coin while its price is above its 30 day average and sell it"
        " when it is below. At most 3 coins, the biggest 30 day gain first.",
        "Μόνο για κρυπτονομίσματα: κράτα ένα νόμισμα όσο η τιμή του είναι πάνω από τον μέσο όρο"
        " 30 ημερών και πούλησέ το όταν είναι κάτω. Το πολύ 3 νομίσματα, πρώτα όσα έχουν τη"
        " μεγαλύτερη άνοδο 30 ημερών.",
        rules(
            "close > sma:30",
            "close < sma:30",
            first="high roc:30",
            most=3,
            classes=("crypto",),
        ),
    ),
    BuildingCase(
        "far_below_the_mean",
        "Buy when the 20 day z-score of the price is under minus 2 and sell when it is over 0."
        " At most 5 stocks, the lowest z-score first.",
        "Αγόρασε όταν το z-score 20 ημερών της τιμής είναι κάτω από μείον 2 και πούλησε όταν"
        " είναι πάνω από 0. Το πολύ 5 μετοχές, πρώτα όσες έχουν το χαμηλότερο z-score.",
        rules("zscore:20 < -2", "zscore:20 > 0", first="low zscore:20", most=5),
    ),
    BuildingCase(
        "let_it_run",
        "Buy when the price closes above the highest high of the last 50 days. Sell only when it"
        " falls 3 average true ranges (20 days) below its highest close since the purchase. At"
        " most 5 stocks, the biggest 50 day gain first.",
        "Αγόρασε όταν η τιμή κλείσει πάνω από το υψηλότερο υψηλό των τελευταίων 50 ημερών."
        " Πούλησε μόνο όταν πέσει 3 μέσα πραγματικά εύρη (ATR 20 ημερών) κάτω από το υψηλότερο"
        " κλείσιμό της από την αγορά. Το πολύ 5 μετοχές, πρώτα όσες έχουν τη μεγαλύτερη άνοδο 50"
        " ημερών.",
        rules(
            "close > donchian_high:50",
            first="high roc:50",
            most=5,
            trailing_stop_atr_multiple=3.0,
            trailing_stop_period=20,
        ),
    ),
    BuildingCase(
        "half_in_cash",
        "Hold stocks with a positive 60 day return and sell them when it is negative. Use half"
        " of the money and keep the rest in cash. At most 5 stocks, the biggest 60 day gain"
        " first.",
        "Κράτα μετοχές με θετική απόδοση 60 ημερών και πούλησέ τες όταν γίνει αρνητική."
        " Χρησιμοποίησε τα μισά χρήματα και κράτα τα υπόλοιπα σε μετρητά. Το πολύ 5 μετοχές,"
        " πρώτα όσες έχουν τη μεγαλύτερη άνοδο 60 ημερών.",
        rules("roc:60 > 0", "roc:60 < 0", first="high roc:60", most=5, share=0.5),
    ),
    BuildingCase(
        "every_hour",
        "Decide every hour on hourly bars. Buy when the price crosses above its 20 bar average"
        " and sell when it crosses below it. At most 3 stocks, the biggest 20 bar gain first.",
        "Αποφάσιζε κάθε ώρα με ωριαίες τιμές. Αγόρασε όταν η τιμή περάσει πάνω από τον μέσο όρο"
        " 20 ωρών και πούλησε όταν περάσει κάτω από αυτόν. Το πολύ 3 μετοχές, πρώτα όσες έχουν τη"
        " μεγαλύτερη άνοδο 20 ωρών.",
        rules(
            "close crosses_above sma:20",
            "close crosses_below sma:20",
            first="high roc:20",
            most=3,
            interval="1h",
        ),
    ),
    BuildingCase(
        "not_overheated",
        "Buy when the price is above its 200 day average, but not when the 14 day RSI is over 70."
        " Sell when the price is below its 200 day average. At most 5 stocks, the biggest 120 day"
        " gain first.",
        "Αγόρασε όταν η τιμή είναι πάνω από τον μέσο όρο 200 ημερών, αλλά όχι όταν το RSI 14"
        " ημερών είναι πάνω από 70. Πούλησε όταν η τιμή είναι κάτω από τον μέσο όρο 200 ημερών."
        " Το πολύ 5 μετοχές, πρώτα όσες έχουν τη μεγαλύτερη άνοδο 120 ημερών.",
        rules(
            "close > sma:200 and rsi:14 < 70",
            "close < sma:200",
            first="high roc:120",
            most=5,
        ),
    ),
    BuildingCase(
        "one_new_a_day",
        "Buy stocks that rose more than 10% in 20 days and sell them when their 20 day return is"
        " negative. Hold at most 10 stocks and buy at most 1 new one a day, the biggest 20 day"
        " gain first.",
        "Αγόρασε μετοχές που ανέβηκαν πάνω από 10% σε 20 ημέρες και πούλησέ τες όταν η απόδοσή"
        " τους 20 ημερών γίνει αρνητική. Κράτα το πολύ 10 μετοχές και αγόραζε το πολύ 1 νέα την"
        " ημέρα, πρώτα όσες έχουν τη μεγαλύτερη άνοδο 20 ημερών.",
        rules("roc:20 > 0.1", "roc:20 < 0", first="high roc:20", most=10, a_day=1),
    ),
    BuildingCase(
        "smooth_rise",
        "Buy stocks whose 20 day efficiency ratio is over 0.5 and whose 20 day return is"
        " positive. Sell when the efficiency ratio is under 0.2. At most 5 stocks, the highest"
        " efficiency ratio first.",
        "Αγόρασε μετοχές με δείκτη αποδοτικότητας (efficiency ratio) 20 ημερών πάνω από 0,5 και"
        " θετική απόδοση 20 ημερών. Πούλησε όταν ο δείκτης αποδοτικότητας είναι κάτω από 0,2. Το"
        " πολύ 5 μετοχές, πρώτα όσες έχουν τον υψηλότερο δείκτη αποδοτικότητας.",
        rules(
            "efficiency_ratio:20 > 0.5 and roc:20 > 0",
            "efficiency_ratio:20 < 0.2",
            first="high efficiency_ratio:20",
            most=5,
        ),
    ),
)
