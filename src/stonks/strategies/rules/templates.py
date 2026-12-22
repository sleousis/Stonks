"""Starting points for a strategy, each titled by its idea (REQ-FLOW-START-2).

Each says what it does, when it fails and who might be on the other side of
its trades, in English and Greek. They are never sorted or picked by a past
return (P1), and a build check proves each one trades often enough on the
stored test bars that a first test is never "too few trades to judge".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Said:
    """One text in English and Greek."""

    en: str
    el: str


@dataclass(frozen=True)
class RuleTemplate:
    id: str
    name: Said
    idea: Said
    fails: Said
    other_side: Said
    spec: dict[str, Any]

    @property
    def title(self) -> str:
        return self.name.en

    @property
    def description(self) -> str:
        return self.idea.en


def _ind(id_: str) -> dict[str, str]:
    return {"type": "indicator", "id": id_}


def _const(value: float) -> dict[str, Any]:
    return {"type": "constant", "value": value}


def _cmp(left: dict, op: str, right: dict) -> dict[str, Any]:
    return {"type": "compare", "left": left, "op": op, "right": right}


BUY_THE_DIP = RuleTemplate(
    id="rsi_mean_reversion",
    name=Said("Buy the dip in strong stocks", "Αγορά στην πτώση δυνατών μετοχών"),
    idea=Said(
        "Buys a stock in a long rise after a few sharp down days, while it still trades above "
        "its 200 day average. Sells when it bounces back.",
        "Αγοράζει μια μετοχή σε μακρά άνοδο μετά από λίγες απότομες πτωτικές ημέρες, ενώ μένει "
        "πάνω από τον μέσο όρο 200 ημερών. Πουλά όταν ανακάμψει.",
    ),
    fails=Said(
        "In a crash strong stocks keep falling too, and a dip turns into a slide.",
        "Σε μια κατάρρευση πέφτουν και οι δυνατές μετοχές, και η πτώση γίνεται κατρακύλα.",
    ),
    other_side=Said(
        "Sellers in a hurry, such as funds that must cut risk at once.",
        "Πωλητές που βιάζονται, όπως ταμεία που πρέπει να μειώσουν αμέσως τον κίνδυνο.",
    ),
    spec={
        "version": 1,
        "name": "Buy the dip in strong stocks",
        "interval": "1d",
        "universe": {"asset_classes": ["equity"]},
        "indicators": [
            {"id": "rsi2", "kind": "rsi", "period": 2},
            {"id": "sma200", "kind": "sma", "period": 200},
            {"id": "close", "kind": "close"},
        ],
        "entry": {
            "type": "all",
            "conditions": [
                _cmp(_ind("rsi2"), "<", _const(10)),
                _cmp(_ind("close"), ">", _ind("sma200")),
            ],
        },
        "exit": _cmp(_ind("rsi2"), ">", _const(70)),
        "exit_when_entry_false": False,
        "rank": {"by": "rsi2", "order": "asc"},
        "sizing": {"max_positions": 5, "allocation": 1.0},
        "risk": {"stop_loss_pct": 0.08, "take_profit_pct": None},
    },
)

RIDE_THE_TREND = RuleTemplate(
    id="sma_trend_following",
    name=Said("Ride the trend", "Ακολούθησε την τάση"),
    idea=Said(
        "Holds a stock while its 20 day average stays above its 50 day average. Sells when "
        "it drops back below.",
        "Κρατά μια μετοχή όσο ο μέσος όρος 20 ημερών μένει πάνω από τον μέσο όρο 50 ημερών. "
        "Πουλά όταν πέσει ξανά κάτω.",
    ),
    fails=Said(
        "When prices go back and forth with no trend, it buys late and sells late, again "
        "and again.",
        "Όταν οι τιμές πάνε πάνω κάτω χωρίς τάση, αγοράζει αργά και πουλά αργά, ξανά και ξανά.",
    ),
    other_side=Said(
        "People who sell a rising stock too early, or wait too long to buy it back.",
        "Όσοι πουλούν νωρίς μια μετοχή που ανεβαίνει ή αργούν να την ξαναγοράσουν.",
    ),
    spec={
        "version": 1,
        "name": "Ride the trend",
        "interval": "1d",
        "universe": {"asset_classes": ["equity"]},
        "indicators": [
            {"id": "sma20", "kind": "sma", "period": 20},
            {"id": "sma50", "kind": "sma", "period": 50},
            {"id": "roc20", "kind": "roc", "period": 20},
        ],
        "entry": _cmp(_ind("sma20"), ">", _ind("sma50")),
        "exit": _cmp(_ind("sma20"), "crosses_below", _ind("sma50")),
        "exit_when_entry_false": False,
        "rank": {"by": "roc20", "order": "desc"},
        "sizing": {"max_positions": 5, "allocation": 1.0},
        "risk": {"stop_loss_pct": None, "take_profit_pct": None},
    },
)

BUY_A_NEW_HIGH = RuleTemplate(
    id="donchian_breakout",
    name=Said("Buy a new high", "Αγορά σε νέο υψηλό"),
    idea=Said(
        "Buys when the price closes above its highest close of the last 20 days. Sells under "
        "the lowest of the last 10 days, or after a 10% fall.",
        "Αγοράζει όταν η τιμή κλείνει πάνω από το υψηλότερο κλείσιμο των τελευταίων 20 "
        "ημερών. Πουλά κάτω από το χαμηλότερο των τελευταίων 10 ημερών ή μετά από πτώση 10%.",
    ),
    fails=Said(
        "Many new highs fall straight back, so it takes many small losses while it waits "
        "for a big move.",
        "Πολλά νέα υψηλά γυρίζουν αμέσως πίσω, οπότε παίρνει πολλές μικρές ζημιές μέχρι να "
        "έρθει μια μεγάλη κίνηση.",
    ),
    other_side=Said(
        "Sellers who think a stock at a new high is too dear to keep.",
        "Πωλητές που θεωρούν μια μετοχή σε νέο υψηλό πολύ ακριβή για να την κρατήσουν.",
    ),
    spec={
        "version": 1,
        "name": "Buy a new high",
        "interval": "1d",
        "universe": {"asset_classes": ["equity"]},
        "indicators": [
            {"id": "close", "kind": "close"},
            {"id": "high20", "kind": "donchian_high", "period": 20},
            {"id": "low10", "kind": "donchian_low", "period": 10},
            {"id": "roc20", "kind": "roc", "period": 20},
        ],
        "entry": _cmp(_ind("close"), "crosses_above", _ind("high20")),
        "exit": _cmp(_ind("close"), "<", _ind("low10")),
        "exit_when_entry_false": False,
        "rank": {"by": "roc20", "order": "desc"},
        "sizing": {"max_positions": 5, "allocation": 1.0},
        "risk": {"stop_loss_pct": 0.1, "take_profit_pct": None},
    },
)

GOOD_COMPANIES = RuleTemplate(
    id="good_companies",
    name=Said("Good companies at a fair price", "Καλές εταιρείες σε λογική τιμή"),
    idea=Said(
        "Buys companies that earn a lot on their owners' money while their profit is high "
        "for the price. Sells when the price runs ahead of the profit, or after a 15% fall.",
        "Αγοράζει εταιρείες που βγάζουν πολλά στα χρήματα των μετόχων τους ενώ το κέρδος "
        "τους είναι υψηλό για την τιμή. Πουλά όταν η τιμή ξεφύγει από το κέρδος ή μετά από "
        "πτώση 15%.",
    ),
    fails=Said(
        "Company figures look back. A company can be cheap because its best years are over, "
        "and the next report can be worse.",
        "Τα οικονομικά στοιχεία κοιτούν πίσω. Μια εταιρεία μπορεί να είναι φθηνή επειδή "
        "πέρασαν τα καλά της χρόνια, και η επόμενη έκθεση μπορεί να είναι χειρότερη.",
    ),
    other_side=Said(
        "Investors who chase the newest story and leave dull, profitable companies behind.",
        "Επενδυτές που κυνηγούν την πιο νέα ιστορία και αφήνουν πίσω βαρετές, κερδοφόρες "
        "εταιρείες.",
    ),
    spec={
        "version": 1,
        "name": "Good companies at a fair price",
        "interval": "1d",
        "universe": {"asset_classes": ["equity"]},
        "indicators": [
            {"id": "roe", "kind": "roe"},
            {"id": "ey", "kind": "earnings_yield"},
        ],
        "entry": {
            "type": "all",
            "conditions": [
                _cmp(_ind("roe"), ">", _const(0.15)),
                _cmp(_ind("ey"), ">", _const(0.05)),
            ],
        },
        "exit": _cmp(_ind("ey"), "<", _const(0.04)),
        "exit_when_entry_false": False,
        "rank": {"by": "ey", "order": "desc"},
        "sizing": {"max_positions": 10, "allocation": 1.0},
        "risk": {"stop_loss_pct": 0.15, "take_profit_pct": None},
    },
)

#: In the order a person reads them, never by a past return (P1).
TEMPLATES: dict[str, RuleTemplate] = {
    t.id: t for t in (BUY_THE_DIP, RIDE_THE_TREND, BUY_A_NEW_HIGH, GOOD_COMPANIES)
}
#: The template a person's first visit to the Studio opens (REQ-FLOW-START-1).
FIRST_TEMPLATE = BUY_THE_DIP.id
